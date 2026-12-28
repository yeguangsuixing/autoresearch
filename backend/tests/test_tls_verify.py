"""个人 Agent 平台“跳过 HTTPS 证书校验”选项测试。

用真实本地 HTTPS 自签名服务验证：默认严格校验证书（CERTIFICATE_VERIFY_FAILED），
仅当该平台显式开启 skip_tls_verify 时才跳过校验；同时验证配置保存、运行时目标、
跨平台降级、连接测试和上下文压缩客户端均按各自平台透传该选项。
"""

import datetime
import ipaddress
import json
import ssl
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import select

from app.models import AgentConfig, User
from app.providers.llm import LLMClient, LLMError
from app.services import agent as agent_svc
from app.services import model_catalog as mc
from app.services.draft_agent import _compaction_client


def _self_signed_cert(tmp_path) -> tuple[str, str]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption(),
    ))
    return str(cert_path), str(key_path)


def _start_https_server(tmp_path, seen: list[dict]):
    cert_path, key_path = _self_signed_cert(tmp_path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A003
            return

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen.append({
                "path": self.path, "model": body.get("model"),
                "auth": self.headers.get("authorization", ""),
            })
            data = json.dumps({
                "id": "chatcmpl-tls", "object": "chat.completion", "model": body.get("model"),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "secure-ok"},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"https://127.0.0.1:{server.server_address[1]}/v1"


def test_llm_client_skip_tls_verify_real_https(tmp_path):
    seen: list[dict] = []
    server, url = _start_https_server(tmp_path, seen)
    messages = [{"role": "user", "content": "hi"}]
    try:
        strict = LLMClient(url, "sk-strict", "m", max_retries=0, backoff_seconds=0.0)
        try:
            strict.chat(messages)
            raise AssertionError("严格校验应因自签证书失败")
        except LLMError as exc:
            assert exc.details.get("kind") == "network_error"
            assert "CERTIFICATE_VERIFY_FAILED" in (exc.details.get("exception") or "")
        strict.close()
        assert seen == []

        relaxed = LLMClient(url, "sk-relaxed", "m", max_retries=0, backoff_seconds=0.0, verify_tls=False)
        res = relaxed.chat(messages)
        assert res["content"] == "secure-ok"
        assert seen == [{"path": "/v1/chat/completions", "model": "m", "auth": "Bearer sk-relaxed"}]
        relaxed.close()
    finally:
        server.shutdown()
        server.server_close()


def _providers(url_a: str, url_b: str, *, skip_a: bool | None = True, skip_b: bool | None = False):
    prov_a = {
        "id": "prv_a", "name": "平台 A", "base_url": url_a, "api_key": "sk-a",
        "models": [{"id": "mdl_a1", "model": "model-a", "context_tokens": 32000}],
    }
    if skip_a is not None:
        prov_a["skip_tls_verify"] = skip_a
    prov_b = {
        "id": "prv_b", "name": "平台 B", "base_url": url_b, "api_key": "sk-b",
        "models": [{"id": "mdl_b1", "model": "model-b", "context_tokens": 32000}],
    }
    if skip_b is not None:
        prov_b["skip_tls_verify"] = skip_b
    return [prov_a, prov_b]


def _put(client, headers, providers, purposes=None, routing=None):
    payload = {
        "base_url": providers[0]["base_url"], "model": providers[0]["models"][0]["model"],
        "system_prompt": "规则", "context_tokens": 32000, "providers": providers,
    }
    if purposes is not None:
        payload["purposes"] = purposes
    if routing is not None:
        payload["routing"] = routing
    return client.put("/api/v1/me/agent-config", headers=headers, json=payload)


def test_multi_provider_skip_tls_verify_roundtrip_and_runtime_targets(client, h_admin1, app):
    url_a = "https://self-signed-a.example.invalid/v1"
    url_b = "https://strict-b.example.invalid/v1"
    r = _put(client, h_admin1, _providers(url_a, url_b, skip_a=True, skip_b=False))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["providers"][0]["skip_tls_verify"] is True
    assert data["providers"][1]["skip_tls_verify"] is False
    assert "sk-a" not in json.dumps(data) and "sk-b" not in json.dumps(data)

    # 未传 skip_tls_verify 的旧客户端请求：沿用已保存值
    r = _put(client, h_admin1, _providers(url_a, url_b, skip_a=None, skip_b=None))
    assert r.status_code == 200, r.text
    assert r.json()["providers"][0]["skip_tls_verify"] is True
    assert r.json()["providers"][1]["skip_tls_verify"] is False

    # 显式关闭
    r = _put(client, h_admin1, _providers(url_a, url_b, skip_a=False, skip_b=False))
    assert r.status_code == 200 and r.json()["providers"][0]["skip_tls_verify"] is False

    # 平台 A 跳过校验，平台 B 保持严格校验；跨平台备用与压缩按各自平台生效
    r = _put(
        client, h_admin1, _providers(url_a, url_b, skip_a=True, skip_b=False),
        purposes={"default_model_id": "mdl_a1", "compact_model_id": "mdl_b1", "fallback_model_ids": ["mdl_b1"]},
        routing={"routing_mode": "by_role", "routes": {"director": "mdl_b1"}},
    )
    assert r.status_code == 200, r.text
    settings = app.state.settings
    with app.state.session_factory() as db:
        user = db.scalar(select(User).where(User.email == "admin1@test.local"))
        cfg = db.scalar(select(AgentConfig).where(AgentConfig.user_id == user.id))
        stored = mc.normalize_persisted_providers(cfg.model_providers)
        assert [p["skip_tls_verify"] for p in stored] == [True, False]

        opts = agent_svc.resolve_options(cfg, settings)
        targets = mc.build_runtime_targets(cfg, settings, opts)
        assert targets["primary"]["skip_tls_verify"] is True
        assert targets["model_targets"]["mdl_a1"]["skip_tls_verify"] is True
        assert targets["model_targets"]["mdl_b1"]["skip_tls_verify"] is False
        assert targets["fallback_targets"][0]["verify_tls"] is True

        llm = agent_svc._build_client(settings, cfg, opts)
        assert llm.verify_tls is False
        assert [(s["model"], s["verify_tls"]) for s in llm._candidate_specs] == [
            ("model-a", False), ("model-b", True),
        ]

        dir_opts = agent_svc.resolve_options(cfg, settings, role="director")
        dir_llm = agent_svc._build_client(settings, cfg, dir_opts, role="director")
        assert dir_llm.verify_tls is True
        assert dir_llm.model == "model-b"

        compact = _compaction_client(llm, "mdl_b1")
        assert compact.verify_tls is True
        assert [(s["model"], s["verify_tls"]) for s in compact._candidate_specs] == [
            ("model-b", True), ("model-a", False),
        ]


def test_multi_provider_connection_test_passes_skip_tls_verify(client, h_admin1, app, monkeypatch):
    url_a = "https://self-signed-a.example.invalid/v1"
    url_b = "https://strict-b.example.invalid/v1"
    r = _put(client, h_admin1, _providers(url_a, url_b, skip_a=True, skip_b=False))
    assert r.status_code == 200, r.text

    captured: list[dict] = []

    class FakeLLMClient:
        def __init__(self, base_url, api_key, model, **kwargs):
            self.base_url = base_url
            self.api_key = api_key
            self.model = model
            self.kwargs = kwargs
            captured.append({"base_url": base_url, "api_key": api_key, "model": model, **kwargs})

        def chat(self, messages, **kwargs):
            return {"model": self.model, "content": "OK"}

    monkeypatch.setattr("app.services.llm_config.LLMClient", FakeLLMClient)

    res = client.post("/api/v1/me/agent-config/test", headers=h_admin1,
                      json={"provider_id": "prv_a", "model": "model-a"})
    assert res.status_code == 200 and res.json()["ok"] is True
    assert captured[-1]["base_url"] == url_a and captured[-1]["verify_tls"] is False

    res = client.post("/api/v1/me/agent-config/test", headers=h_admin1,
                      json={"provider_id": "prv_b", "model": "model-b"})
    assert res.status_code == 200 and res.json()["ok"] is True
    assert captured[-1]["base_url"] == url_b and captured[-1]["verify_tls"] is True

    # 界面当前勾选状态可覆盖已保存值（用于新增/修改后未保存前测试连接）
    res = client.post("/api/v1/me/agent-config/test", headers=h_admin1,
                      json={"provider_id": "prv_a", "model": "model-a", "skip_tls_verify": False})
    assert res.status_code == 200 and res.json()["ok"] is True
    assert captured[-1]["verify_tls"] is True

    # 未保存的新平台也可显式跳过校验
    res = client.post("/api/v1/me/agent-config/test", headers=h_admin1,
                      json={"base_url": url_b, "model": "model-x", "api_key": "sk-x", "skip_tls_verify": True})
    assert res.status_code == 200 and res.json()["ok"] is True
    assert captured[-1]["base_url"] == url_b and captured[-1]["verify_tls"] is False

    res = client.post("/api/v1/me/agent-config/test", headers=h_admin1,
                      json={"base_url": url_b, "model": "model-x", "api_key": "sk-x"})
    assert res.status_code == 200 and res.json()["ok"] is True
    assert captured[-1]["verify_tls"] is True
