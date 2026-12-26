import{d as Q,a as l,c as b,b as t,t as i,i as p,_ as w,o as $,b2 as v,f as y,F as f,n as A,g as e,p as o,r as I,K as B,z as P,j as q,H as j}from"./index-DQEoNq3y.js";const z={class:"doc-code"},M={class:"doc-code-bar"},V={class:"doc-code-label"},G={class:"doc-pre"},J=Q({__name:"CodeBlock",props:{code:{},label:{}},setup(T){const n=T,c=p(!1);let m;async function k(){var u;try{if((u=navigator.clipboard)!=null&&u.writeText)await navigator.clipboard.writeText(n.code);else{const r=document.createElement("textarea");r.value=n.code,r.setAttribute("readonly",""),r.style.position="fixed",r.style.opacity="0",document.body.appendChild(r),r.select(),document.execCommand("copy"),document.body.removeChild(r)}c.value=!0,m&&window.clearTimeout(m),m=window.setTimeout(()=>{c.value=!1},1500)}catch{c.value=!1}}return(u,r)=>(l(),b("div",z,[t("div",M,[t("span",V,i(T.label||"代码"),1),t("button",{type:"button",class:"small doc-copy","data-testid":"doc-copy",onClick:k},i(c.value?"已复制":"复制"),1)]),t("pre",G,[t("code",null,i(T.code),1)])]))}}),s=w(J,[["__scopeId","data-v-e9808ecc"]]),X={class:"wiki-page"},Z={id:"status",class:"panel","data-testid":"webhook-status"},tt={class:"between"},dt=["disabled"],et={key:0,class:"muted wiki-status-loading"},at={key:1,class:"wiki-status-error","data-testid":"webhook-status-error"},ot={class:"wiki-status-grid"},st={"data-testid":"webhook-min-severity"},it={class:"muted"},lt={"data-testid":"webhook-host"},bt={key:0,class:"muted"},nt={"data-testid":"webhook-last-sent"},rt={key:0,class:"wiki-config-hint","data-testid":"webhook-config-hint"},vt={key:1,class:"muted wiki-status-note"},ct={class:"wiki-test-row"},ut=["disabled"],pt={id:"webhook",class:"panel"},mt={class:"wiki-events"},gt={class:"wiki-event-group"},ht={class:"wiki-event-group"},kt={class:"wiki-event-group"},yt={id:"notifications-api",class:"panel"},_t={id:"database",class:"panel"},St={class:"between"},Ot=["disabled"],ft={class:"wiki-db-card","data-testid":"db-status"},Tt={key:0,class:"muted wiki-status-loading"},Lt={key:1,class:"wiki-status-error","data-testid":"db-status-error"},Et={class:"wiki-status-grid"},Bt={"data-testid":"db-driver"},Rt={"data-testid":"db-version"},xt={"data-testid":"db-name"},At={key:0,class:"wiki-config-hint","data-testid":"db-sqlite-hint"},It={key:1,class:"muted wiki-status-note"},Pt={key:2,class:"muted wiki-status-note"},qt={id:"upgrade",class:"panel","data-testid":"wiki-upgrade"},Qt=`export ORBIT_NOTIFY_WEBHOOK_URL="https://hooks.example.com/orbit"
# 可选，默认 critical；联调时可临时改为 info
export ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY="critical"

# 修改环境变量后重启 Orbit 服务，再访问 /wiki 查看状态卡片`,wt=`{
  "id": 123,
  "kind": "train_failed",
  "severity": "critical",
  "title": "实验 #12 训练失败",
  "body": "退出码 1，日志末尾：CUDA out of memory",
  "link_path": "/goals/4",
  "created_at": "2026-12-25 10:05:00",
  "user_id": 7
}`,Ut=`# receiver.py
# pip install fastapi uvicorn
import os

from fastapi import FastAPI, HTTPException, Request

TOKEN = os.environ.get("ORBIT_HOOK_TOKEN", "")
app = FastAPI()


@app.post("/orbit/webhook/{token}")
async def orbit_webhook(token: str, request: Request):
    if TOKEN and token != TOKEN:
        raise HTTPException(status_code=403, detail="invalid token")
    payload = await request.json()
    # 用 id 做幂等去重；重复投递直接返回 200
    print("收到通知", payload["id"], payload["severity"], payload["title"])
    return {"ok": True}

# 启动：uvicorn receiver:app --host 0.0.0.0 --port 9000
# 配置：ORBIT_NOTIFY_WEBHOOK_URL=http://<orbit-host>:9000/orbit/webhook/<随机串>`,Nt=`// receiver.js
// npm init -y && npm i express
const express = require("express");

const app = express();
app.use(express.json());

app.post("/orbit/webhook", (req, res) => {
  const { id, kind, severity, title } = req.body;
  console.log("收到通知", id, kind, severity, title);
  res.json({ ok: true }); // 尽快返回 2xx
});

app.listen(9000, () => console.log("webhook listening on :9000"));`,Wt=`#!/usr/bin/env bash
# hook-handler.sh：配合 nc -e 逐行读取请求头，按 Content-Length 读取 JSON 并回显
len=0
while IFS= read -r line; do
  line=\${line%$'\\r'}
  [ -z "$line" ] && break
  case "$line" in
    Content-Length:*) len=\${line#*: }; len=\${len// /} ;;
  esac
done
body=$(head -c "$len")
printf '%s\\n' "$body" | tee -a /tmp/orbit-webhook.log

printf 'HTTP/1.1 200 OK\\r\\nContent-Type: application/json\\r\\nConnection: close\\r\\n\\r\\n{"ok":true}\\n'

# 启动（需要支持 -e 的传统 netcat，如 netcat-traditional）：
# while true; do nc -l -p 9000 -e ./hook-handler.sh; done
#
# 本机自测：
# curl -sS -X POST http://127.0.0.1:9000/orbit/webhook \\
#   -H 'Content-Type: application/json' \\
#   -d '{"id":1,"kind":"test","severity":"info","title":"本地测试"}'`,Ht=`# 方式一：临时 HTTP 服务，观察是否有请求打进来（POST 会得到 501，属正常）
python -m http.server 9000

# 方式二：用 nc 监听并打印原始请求（macOS / Linux）
nc -l 9000

# 然后把 ORBIT_NOTIFY_WEBHOOK_URL 指向 http://<本机IP>:9000/orbit
# 修改环境变量后重启 Orbit 服务，并在页面点「发送测试通知」`,Dt=`# 最近 50 条通知与未读数
curl -H "Authorization: Bearer $ORBIT_TOKEN" \\
  http://127.0.0.1:8000/api/v1/notifications?limit=50

# 标记指定通知已读
curl -X POST -H "Authorization: Bearer $ORBIT_TOKEN" \\
  -H 'Content-Type: application/json' \\
  -d '{"ids":[123,124]}' \\
  http://127.0.0.1:8000/api/v1/notifications/read

# 全部已读
curl -X POST -H "Authorization: Bearer $ORBIT_TOKEN" \\
  -H 'Content-Type: application/json' -d '{"all":true}' \\
  http://127.0.0.1:8000/api/v1/notifications/read`,Ct=`# 切换到 PostgreSQL（示例：本机 docker compose，端口 15433）
export ORBIT_DATABASE_URL="postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit"

# 修改环境变量后重启 Orbit 服务
# 回退时改回默认 SQLite：
# export ORBIT_DATABASE_URL="sqlite:///./orbit.db"`,Yt=`# 在仓库根目录启动 PostgreSQL（端口 15433）
docker compose -f docker-compose.postgres.yml up -d

# 查看服务与健康状态（数据库显示 healthy 后再启动 Orbit）
docker compose -f docker-compose.postgres.yml ps

# 容器内探测数据库是否可连接（<service> 为 compose 中的服务名）
docker compose -f docker-compose.postgres.yml exec <service> pg_isready -U orbit -d orbit

# 查看日志；stop 不会删除数据卷
docker compose -f docker-compose.postgres.yml logs -f
docker compose -f docker-compose.postgres.yml stop`,Kt=`# 1) 演练：只读 SQLite，逐表打印行数，不写 PostgreSQL
python -m scripts.migrate_sqlite_to_pg \\
  --sqlite ./orbit.db \\
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \\
  --dry-run

# 2) 正式迁移：--truncate 先清空目标表，适合首次切换或重复演练
python -m scripts.migrate_sqlite_to_pg \\
  --sqlite ./orbit.db \\
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \\
  --truncate

# 3) 迁移完成后重启 Orbit，环境变量指向同一个 PostgreSQL`,Ft=`# 表清单：SQLite 与 PostgreSQL 应一致
sqlite3 ./orbit.db "select name from sqlite_master where type='table' order by name;"
psql "postgresql://orbit:orbit@127.0.0.1:15433/orbit" -c "\\dt"

# 逐表对比行数（<表名> 换成实际表名）
sqlite3 ./orbit.db "select count(*) from <表名>;"
psql "postgresql://orbit:orbit@127.0.0.1:15433/orbit" -c "select count(*) from <表名>;"

# 抽查自增序列是否已按最大 id 重置
psql "postgresql://orbit:orbit@127.0.0.1:15433/orbit" \\
  -c "select sequencename, last_value from pg_sequences order by sequencename;"`,$t=`# 回退：改回默认 SQLite 并重启 Orbit
export ORBIT_DATABASE_URL="sqlite:///./orbit.db"

# 或者直接移除该变量（默认值就是 sqlite:///./orbit.db）
unset ORBIT_DATABASE_URL

# SQLite 文件仍保留切换前的数据；需要 PostgreSQL 中的新数据时先导出再回退`,jt=`# 停服后备份 SQLite（含 WAL / SHM）
cp -a orbit.db "orbit.db.bak-$(date +%Y%m%d%H%M%S)"

# PostgreSQL 全量备份（custom 格式，便于 pg_restore）
pg_dump -h 127.0.0.1 -p 15433 -U orbit -d orbit \\
  -Fc -f "orbit-$(date +%Y%m%d).dump"

# 恢复示例
pg_restore -h 127.0.0.1 -p 15433 -U orbit -d orbit \\
  --clean --if-exists "orbit-20261225.dump"`,zt=`# backend 目录、停止服务后执行：用 sqlite3 backup API 生成一致备份（含 WAL 中已提交的数据）
python -c "import sqlite3, datetime; s = sqlite3.connect('orbit.db'); d = sqlite3.connect('orbit.db.bak-' + datetime.datetime.now().strftime('%Y%m%d%H%M%S')); s.backup(d); d.close(); s.close()"

# 记录当前提交，便于对照与回退
git rev-parse --short HEAD`,Mt=`# 仓库根目录：先确认本地没有未提交改动
git status --short

# 快进拉取 main；若因本地改动失败，先提交、暂存或还原
git pull --ff-only origin main

# 确认前端构建产物与提交一致（dist 随仓库提交，无输出即正常）
git status --short frontend/dist`,Vt=`# 仓库根目录，Windows：
backend\\.venv\\Scripts\\python.exe -m pip install -e backend

# 仓库根目录，macOS / Linux：
backend/.venv/bin/python -m pip install -e backend

# 也可以只补装本次新增的 PostgreSQL 驱动（在 backend 目录执行）
python -m pip install "psycopg[binary]>=3.2"`,Gt=`# 继续使用默认 SQLite：不要设置 ORBIT_DATABASE_URL，按原来的方式重启服务
# 数据库仍是 backend/orbit.db，升级不会改动其中数据

# 重启后确认健康检查（端口按实际部署调整）
curl -s http://127.0.0.1:8000/healthz`,Jt=`# 仓库根目录：后台启动 PostgreSQL
docker compose -f docker-compose.postgres.yml up -d

# 确认容器就绪，STATUS 应显示 orbit-postgres ... (healthy)
docker ps --filter name=orbit-postgres

# 首次启动初始化数据目录可能需要几十秒；异常时查看日志
docker compose -f docker-compose.postgres.yml logs -f`,Xt=`# backend 目录：生成一份一致的 SQLite 副本供迁移使用（Windows / macOS / Linux 通用）
python -c "import sqlite3; s = sqlite3.connect('orbit.db'); d = sqlite3.connect('orbit.db.pgcopy'); s.backup(d); d.close(); s.close()"`,Zt=`# backend 目录：先按模型建好目标表（可重复执行）
python -c "from app.db.session import make_engine, init_schema; init_schema(make_engine('postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit'))"`,td=`# backend 目录：先演练，只读 SQLite 并逐表打印行数
python -m scripts.migrate_sqlite_to_pg \\
  --sqlite ./orbit.db.pgcopy \\
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \\
  --dry-run

# 再正式迁移：--truncate 先清空目标同名表，适合首次切换或重复演练
python -m scripts.migrate_sqlite_to_pg \\
  --sqlite ./orbit.db.pgcopy \\
  --pg "postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit" \\
  --truncate

# 直接迁移 ./orbit.db 也可以；使用副本可避免迁移期间的文件锁冲突`,dd=`# Windows：写进计划任务实际执行的启动脚本
$env:ORBIT_DATABASE_URL = 'postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit'

# macOS / Linux：systemd 用 Environment=，或在启动前 export
export ORBIT_DATABASE_URL="postgresql+psycopg://orbit:orbit@127.0.0.1:15433/orbit"`,ed=`# 登录后查询当前数据库（<token> 换成自己的 Bearer Token）
curl -s -H "Authorization: Bearer <token>" \\
  http://127.0.0.1:8000/api/v1/system/database

# 期望 dialect 为 postgresql，例如：
# {"dialect":"postgresql","driver":"psycopg","version":"PostgreSQL 18.x","database":"orbit"}

# 再对照迁移输出的逐表 source / target 行数，确认一致`,ad=`# Windows：删除环境变量后重启服务
Remove-Item Env:ORBIT_DATABASE_URL

# macOS / Linux：unset，或从 systemd 配置里删掉 Environment=
unset ORBIT_DATABASE_URL

# 回退前如需保留 PostgreSQL 中的新数据，先导出
pg_dump -h 127.0.0.1 -p 15433 -U orbit -d orbit \\
  -Fc -f "orbit-before-rollback.dump"`,od=Q({__name:"WikiView",setup(T){const n=p(null),c=p(!1),m=p(""),k=p(!1),u=p(""),r=p("");let L=0;const U=B(()=>{var a;return(a=n.value)!=null&&a.last_sent_at?j(n.value.last_sent_at):"暂无记录"}),N=B(()=>{var d;const a=String(((d=n.value)==null?void 0:d.min_severity)||"");return a==="info"?"全部通知":a==="warning"?"警告及以上":a==="critical"?"仅严重":""});function W(a){return{enabled:!!(a!=null&&a.enabled),min_severity:String((a==null?void 0:a.min_severity)||"critical"),url_host:String((a==null?void 0:a.url_host)||""),transport:String((a==null?void 0:a.transport)||""),last_sent_at:a!=null&&a.last_sent_at?String(a.last_sent_at):null}}async function R(){const a=++L;c.value=!0,m.value="";try{const d=await P.get("/notify-webhook/status");if(a!==L)return;n.value=W(d)}catch(d){if(a!==L)return;m.value=q(d)||"读取状态失败"}finally{a===L&&(c.value=!1)}}async function H(){if(!k.value){k.value=!0,u.value="",r.value="";try{const a=await P.post("/notify-webhook/test");if(a!=null&&a.ok){const d=Number(a.sent);u.value=Number.isFinite(d)&&d>0?`已发送 ${d} 条测试通知，请检查接收端`:"测试通知已提交，请检查接收端",r.value="ok"}else a!=null&&a.enabled?(u.value=`发送失败：${(a==null?void 0:a.error)||"未知错误"}`,r.value="error"):(u.value="Webhook 未配置：请先在服务端设置环境变量 ORBIT_NOTIFY_WEBHOOK_URL 并重启服务",r.value="muted")}catch(a){u.value=`发送失败：${q(a)||"未知错误"}`,r.value="error"}finally{k.value=!1}}}const g=p(null),S=p(!1),O=p("");let E=0;const _=B(()=>{var a;return String(((a=g.value)==null?void 0:a.dialect)||"").toLowerCase()}),D=B(()=>{var a;return _.value==="postgresql"||_.value==="postgres"?"PostgreSQL":_.value==="sqlite"?"SQLite":(a=g.value)!=null&&a.dialect?String(g.value.dialect):"未知"});function C(a){return{dialect:String((a==null?void 0:a.dialect)||""),driver:String((a==null?void 0:a.driver)||""),version:a!=null&&a.version?String(a.version):null,database:String((a==null?void 0:a.database)||"")}}async function x(){const a=++E;S.value=!0,O.value="";try{const d=await P.get("/system/database");if(a!==E)return;g.value=C(d)}catch(d){if(a!==E)return;O.value=q(d)||"读取数据库信息失败"}finally{a===E&&(S.value=!1)}}$(()=>{R(),x()});const Y=["train_failed","contract_blocked","agent_unconfigured","reply_save_failed","env_unreachable","scheduler_stalled","breeding_failed（failed / cancelled）"],K=["dispatch_failed","goal_state（异常）","strategy_failed","brief_failed","dialog_truncated / context_limit / tool_rounds","disk_low","stagnant","queued_expired","restart_summary","breeding_failed（partial）","breeding_register_failed"],F=["experiment_done","experiment_best","breeding_registered","daily_digest","env_recovered","scheduler_recovered","goal_state（恢复）"];return(a,d)=>(l(),b("div",X,[d[66]||(d[66]=v('<div class="wiki-head" data-v-2b3d4891><div class="wiki-head-text" data-v-2b3d4891><h1 data-v-2b3d4891>接入文档</h1><p class="muted" data-v-2b3d4891> 把 Orbit 的通知接到你的 IM、工单系统或自动化平台。站内铃铛始终可用，Webhook 是可选的外发通道。 页面末尾还包含数据库（PostgreSQL）的切换、迁移与回退说明，以及从旧版本升级到当前 main 的环境升级指南。 </p></div><nav class="wiki-toc" aria-label="本页目录" data-v-2b3d4891><a href="#overview" data-v-2b3d4891>概览</a><a href="#webhook" data-v-2b3d4891>Webhook 接入</a><a href="#status" data-v-2b3d4891>状态与测试</a><a href="#troubleshooting" data-v-2b3d4891>排错</a><a href="#notifications-api" data-v-2b3d4891>站内通知 API</a><a href="#database" data-v-2b3d4891>数据库（PostgreSQL）</a><a href="#upgrade" data-v-2b3d4891>环境升级</a></nav></div><section id="overview" class="panel" data-v-2b3d4891><h2 data-v-2b3d4891>概览</h2><p data-v-2b3d4891><b data-v-2b3d4891>通知中心</b>统一承接实验失败、目标状态变化、调度异常、环境不可达等系统事件，并按严重度 <code data-v-2b3d4891>info</code> / <code data-v-2b3d4891>warning</code> / <code data-v-2b3d4891>critical</code> 分级。 </p><div class="wiki-cols" data-v-2b3d4891><div data-v-2b3d4891><h4 data-v-2b3d4891>站内通知（始终可用）</h4><p data-v-2b3d4891>顶栏铃铛、未读徽标与通知面板由后端 <code data-v-2b3d4891>GET /notifications</code> 提供，无需任何额外配置，登录即可使用。</p></div><div data-v-2b3d4891><h4 data-v-2b3d4891>Webhook（可选外发）</h4><p data-v-2b3d4891> 配置 <code data-v-2b3d4891>ORBIT_NOTIFY_WEBHOOK_URL</code> 后，达到最小级别的通知会以 <code data-v-2b3d4891>POST application/json</code> 推送到你的地址；未配置时只保留站内通知，不影响业务。 </p></div></div><p class="muted wiki-chain" data-v-2b3d4891> 链路：业务事件 → 通知中心写入站内通知 → 达到 <code data-v-2b3d4891>ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY</code> 的通知 → POST 到 Webhook。 </p></section>',2)),t("section",Z,[t("div",tt,[d[0]||(d[0]=t("h2",{style:{margin:"0"}},"Webhook 状态",-1)),t("button",{class:"small",type:"button","data-testid":"webhook-status-refresh",disabled:c.value,onClick:R},i(c.value?"刷新中…":"刷新"),9,dt)]),c.value&&!n.value&&!m.value?(l(),b("div",et," 正在读取 Webhook 状态… ")):y("",!0),m.value?(l(),b("div",at,[t("span",null,"状态读取失败："+i(m.value),1),t("button",{class:"small",type:"button","data-testid":"webhook-status-retry",onClick:R},"重试")])):y("",!0),n.value?(l(),b(f,{key:2},[t("div",ot,[t("div",null,[d[1]||(d[1]=t("span",{class:"muted"},"状态",-1)),t("b",null,[t("span",{class:A(["tag",n.value.enabled?"run":"gray"]),"data-testid":"webhook-enabled"},i(n.value.enabled?"已启用":"未启用"),3)])]),t("div",null,[d[2]||(d[2]=t("span",{class:"muted"},"最小级别",-1)),t("b",st,i(n.value.min_severity||"—"),1),t("small",it,i(N.value),1)]),t("div",null,[d[3]||(d[3]=t("span",{class:"muted"},"目标 host",-1)),t("b",lt,i(n.value.url_host||"—"),1),n.value.transport?(l(),b("small",bt,i(n.value.transport),1)):y("",!0)]),t("div",null,[d[4]||(d[4]=t("span",{class:"muted"},"最近一次成功外发",-1)),t("b",nt,i(U.value),1)])]),n.value.enabled?(l(),b("p",vt," Webhook 已启用。若接收端迟迟没有请求，请先点「发送测试通知」，再对照下方「排错」检查。 ")):(l(),b("p",rt,[...d[5]||(d[5]=[e(" 尚未启用：请在 Orbit 服务端设置环境变量 ",-1),t("code",null,"ORBIT_NOTIFY_WEBHOOK_URL",-1),e("，可选设置 ",-1),t("code",null,"ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY",-1),e("，然后重启服务。站内通知不受影响。 ",-1)])]))],64)):y("",!0),t("div",ct,[t("button",{class:"primary small",type:"button","data-testid":"webhook-test-btn",disabled:k.value,onClick:H},i(k.value?"发送中…":"发送测试通知"),9,ut),t("span",{class:A(["wiki-test-result",r.value]),"data-testid":"webhook-test-result","aria-live":"polite"},i(u.value),3)])]),t("section",pt,[d[9]||(d[9]=t("h2",null,"Webhook 接入",-1)),d[10]||(d[10]=t("p",null," Webhook 采用最简单的 HTTP 回调：Orbit 主动向你配置的 URL 发送 JSON。适合接入飞书/钉钉机器人中转、 企业微信应用、工单系统或自建告警平台。 ",-1)),d[11]||(d[11]=t("h3",null,"1. 启用方式",-1)),d[12]||(d[12]=t("p",null,"在 Orbit 服务进程的环境变量中设置以下变量，然后重启服务：",-1)),o(s,{label:"环境变量",code:Qt}),d[13]||(d[13]=v('<div class="scroll" data-v-2b3d4891><table class="wiki-table" data-v-2b3d4891><thead data-v-2b3d4891><tr data-v-2b3d4891><th data-v-2b3d4891>变量</th><th data-v-2b3d4891>必填</th><th data-v-2b3d4891>说明</th></tr></thead><tbody data-v-2b3d4891><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>ORBIT_NOTIFY_WEBHOOK_URL</code></td><td data-v-2b3d4891>是</td><td data-v-2b3d4891>接收端完整 URL，例如 <code data-v-2b3d4891>https://hooks.example.com/orbit</code>。未设置时 Webhook 关闭。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY</code></td><td data-v-2b3d4891>否</td><td data-v-2b3d4891>最小外发级别：<code data-v-2b3d4891>info</code> / <code data-v-2b3d4891>warning</code> / <code data-v-2b3d4891>critical</code>，默认 <code data-v-2b3d4891>critical</code>。</td></tr></tbody></table></div><p class="muted" data-v-2b3d4891> 修改环境变量必须重启服务才会生效；重启后可在上方状态卡片确认「已启用」、目标 host 与最小级别。 </p><h3 data-v-2b3d4891>2. 请求约定</h3><div class="scroll" data-v-2b3d4891><table class="wiki-table" data-v-2b3d4891><tbody data-v-2b3d4891><tr data-v-2b3d4891><th data-v-2b3d4891>方法</th><td data-v-2b3d4891><code data-v-2b3d4891>POST</code></td></tr><tr data-v-2b3d4891><th data-v-2b3d4891>Content-Type</th><td data-v-2b3d4891><code data-v-2b3d4891>application/json</code></td></tr><tr data-v-2b3d4891><th data-v-2b3d4891>超时</th><td data-v-2b3d4891>5 秒；超时按失败处理</td></tr><tr data-v-2b3d4891><th data-v-2b3d4891>投递语义</th><td data-v-2b3d4891>至少一次（at-least-once），服务重启或重试可能重复投递</td></tr><tr data-v-2b3d4891><th data-v-2b3d4891>成功判定</th><td data-v-2b3d4891>接收端返回 <code data-v-2b3d4891>2xx</code>；非 2xx 或网络错误视为失败</td></tr><tr data-v-2b3d4891><th data-v-2b3d4891>鉴权</th><td data-v-2b3d4891> 当前版本不发送签名头。建议把随机 token 放进 URL（路径或查询串），接收端校验后再处理； 不要把 Webhook URL 提交到公开仓库。 </td></tr></tbody></table></div><h3 data-v-2b3d4891>3. 请求体</h3><p data-v-2b3d4891>一次请求携带一条通知，字段完整示例：</p>',6)),o(s,{label:"POST body",code:wt}),d[14]||(d[14]=v('<div class="scroll" data-v-2b3d4891><table class="wiki-table" data-v-2b3d4891><thead data-v-2b3d4891><tr data-v-2b3d4891><th data-v-2b3d4891>字段</th><th data-v-2b3d4891>类型</th><th data-v-2b3d4891>说明</th></tr></thead><tbody data-v-2b3d4891><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>id</code></td><td data-v-2b3d4891>number</td><td data-v-2b3d4891>通知 ID，全局唯一，推荐用于幂等去重。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>kind</code></td><td data-v-2b3d4891>string</td><td data-v-2b3d4891>事件类型，如 <code data-v-2b3d4891>train_failed</code>。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>severity</code></td><td data-v-2b3d4891>string</td><td data-v-2b3d4891><code data-v-2b3d4891>info</code> / <code data-v-2b3d4891>warning</code> / <code data-v-2b3d4891>critical</code>。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>title</code></td><td data-v-2b3d4891>string</td><td data-v-2b3d4891>一句话标题。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>body</code></td><td data-v-2b3d4891>string</td><td data-v-2b3d4891>详情，可能是多行日志摘要。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>link_path</code></td><td data-v-2b3d4891>string</td><td data-v-2b3d4891>站内相对路径，如 <code data-v-2b3d4891>/goals/4</code>，可拼到 Orbit 域名后跳转。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>created_at</code></td><td data-v-2b3d4891>string</td><td data-v-2b3d4891>通知创建时间，<code data-v-2b3d4891>YYYY-MM-DD HH:mm:ss</code>（东八区）。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>user_id</code></td><td data-v-2b3d4891>number</td><td data-v-2b3d4891>通知所属用户。</td></tr></tbody></table></div><h3 data-v-2b3d4891>4. 事件类型</h3><p data-v-2b3d4891> 下表是默认分级，便于选择阈值；实际是否外发<strong data-v-2b3d4891>以服务端配置的阈值为准</strong>。 同一个 <code data-v-2b3d4891>kind</code> 可能因结果不同落在不同级别（例如 <code data-v-2b3d4891>breeding_failed</code> 的 failed / cancelled 与 partial、<code data-v-2b3d4891>goal_state</code> 的异常与恢复）。 </p>',3)),t("div",mt,[t("div",gt,[d[6]||(d[6]=t("h4",null,[t("span",{class:"tag fail"},"critical"),e(" 严重")],-1)),t("ul",null,[(l(),b(f,null,I(Y,h=>t("li",{key:"c-"+h},[t("code",null,i(h),1)])),64))])]),t("div",ht,[d[7]||(d[7]=t("h4",null,[t("span",{class:"tag best"},"warning"),e(" 警告")],-1)),t("ul",null,[(l(),b(f,null,I(K,h=>t("li",{key:"w-"+h},[t("code",null,i(h),1)])),64))])]),t("div",kt,[d[8]||(d[8]=t("h4",null,[t("span",{class:"tag gray"},"info"),e(" 信息")],-1)),t("ul",null,[(l(),b(f,null,I(F,h=>t("li",{key:"i-"+h},[t("code",null,i(h),1)])),64))])])]),d[15]||(d[15]=v('<p class="muted" data-v-2b3d4891> 默认 <code data-v-2b3d4891>critical</code> 只会外发严重事件；联调时可临时把最小级别调到 <code data-v-2b3d4891>info</code>， 确认链路后再调回。 </p><h3 data-v-2b3d4891>5. 接收端示例</h3><p data-v-2b3d4891> 以下示例都可直接运行。把 <code data-v-2b3d4891>ORBIT_NOTIFY_WEBHOOK_URL</code> 指向对应地址即可； URL 中的 <code data-v-2b3d4891>&lt;随机串&gt;</code> 建议替换为足够长的随机 token。 </p><h4 data-v-2b3d4891>FastAPI（Python）</h4>',4)),o(s,{label:"receiver.py",code:Ut}),d[16]||(d[16]=t("p",{class:"muted"},[e(" 启动："),t("code",null,"uvicorn receiver:app --host 0.0.0.0 --port 9000"),e("； 配置："),t("code",null,"ORBIT_NOTIFY_WEBHOOK_URL=http://<orbit-host>:9000/orbit/webhook/<随机串>"),e("。 ")],-1)),d[17]||(d[17]=t("h4",null,"Node / Express",-1)),o(s,{label:"receiver.js",code:Nt}),d[18]||(d[18]=t("p",{class:"muted"},[e(" 启动："),t("code",null,"node receiver.js"),e("；配置： "),t("code",null,"ORBIT_NOTIFY_WEBHOOK_URL=http://<orbit-host>:9000/orbit/webhook"),e("。 ")],-1)),d[19]||(d[19]=t("h4",null,"Shell（netcat + while read）",-1)),d[20]||(d[20]=t("p",{class:"muted"},[e(" 适合在没有 Python/Node 的机器上临时抓包。需要支持 "),t("code",null,"-e"),e(" 的传统 netcat （如 Debian/Ubuntu 的 "),t("code",null,"netcat-traditional"),e("）。 ")],-1)),o(s,{label:"hook-handler.sh",code:Wt}),d[21]||(d[21]=v('<p class="muted" data-v-2b3d4891> 先 <code data-v-2b3d4891>chmod +x hook-handler.sh</code>，再按脚本末尾的命令启动； 收到的 JSON 会打印在终端并追加到 <code data-v-2b3d4891>/tmp/orbit-webhook.log</code>。 </p><h3 data-v-2b3d4891>6. 幂等与重试建议</h3><ul class="wiki-list" data-v-2b3d4891><li data-v-2b3d4891><b data-v-2b3d4891>按 <code data-v-2b3d4891>id</code> 去重</b>：把已处理的 id 写入 Redis Set、数据库唯一键或本地持久化集合；重复请求直接返回 200。</li><li data-v-2b3d4891><b data-v-2b3d4891>快速返回</b>：接收端只做校验和入队，耗时处理放到后台，避免 5 秒超时。</li><li data-v-2b3d4891><b data-v-2b3d4891>失败要明确</b>：返回非 2xx 会被视为失败并触发重试；不要用 200 掩盖处理失败。</li><li data-v-2b3d4891><b data-v-2b3d4891>允许重复</b>：投递语义是至少一次，重启、超时重试都可能产生重复，业务侧必须幂等。</li><li data-v-2b3d4891><b data-v-2b3d4891>保留原始请求</b>：排错时记录请求头、body 与响应码，至少保留最近若干条。</li></ul><h3 id="troubleshooting" data-v-2b3d4891>7. 排错</h3><p data-v-2b3d4891> 上方状态卡片会显示「已启用 / 未启用」、最小级别、目标 host 和最近一次成功外发时间； 点「发送测试通知」会立即调用 <code data-v-2b3d4891>POST /notify-webhook/test</code>，并显示成功条数、未配置提示或具体错误。 </p><div class="scroll" data-v-2b3d4891><table class="wiki-table" data-v-2b3d4891><thead data-v-2b3d4891><tr data-v-2b3d4891><th data-v-2b3d4891>现象</th><th data-v-2b3d4891>可能原因与处理</th></tr></thead><tbody data-v-2b3d4891><tr data-v-2b3d4891><td data-v-2b3d4891>状态为「未启用」</td><td data-v-2b3d4891>没有设置 <code data-v-2b3d4891>ORBIT_NOTIFY_WEBHOOK_URL</code>，或设置后没有重启服务。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891>状态已启用，但收不到</td><td data-v-2b3d4891>最小级别过高（默认 <code data-v-2b3d4891>critical</code>）。临时改为 <code data-v-2b3d4891>info</code> 后点「发送测试通知」验证。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891>测试返回失败</td><td data-v-2b3d4891>检查 DNS、网络连通性、HTTPS 证书、防火墙，以及接收端是否返回 5xx；错误信息会直接展示。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891>接收端有请求但返回非 2xx</td><td data-v-2b3d4891>Orbit 会按失败重试。先修复接收端逻辑，确认返回 200 且响应体是合法 JSON。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891>同一通知收到多次</td><td data-v-2b3d4891>至少一次投递的正常表现。按 <code data-v-2b3d4891>id</code> 去重，不要依赖「只投递一次」。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891>URL 带 token 仍被伪造</td><td data-v-2b3d4891>当前无签名。请使用长随机 token、HTTPS，并在网关层限制来源 IP；不要把 URL 写进前端或公开文档。</td></tr></tbody></table></div><p data-v-2b3d4891>本地验证是否有请求发出，可以起一个临时接收端观察原始请求：</p>',7)),o(s,{label:"本地抓包",code:Ht}),d[22]||(d[22]=v('<h3 id="status-api" data-v-2b3d4891>状态与测试接口</h3><p data-v-2b3d4891>页面状态卡片与测试按钮使用以下后端接口（前缀 <code data-v-2b3d4891>/api/v1</code>）：</p><div class="scroll" data-v-2b3d4891><table class="wiki-table" data-v-2b3d4891><thead data-v-2b3d4891><tr data-v-2b3d4891><th data-v-2b3d4891>接口</th><th data-v-2b3d4891>响应</th></tr></thead><tbody data-v-2b3d4891><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>GET /notify-webhook/status</code></td><td data-v-2b3d4891><code data-v-2b3d4891>{ enabled, min_severity, url_host, transport, last_sent_at }</code></td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>POST /notify-webhook/test</code></td><td data-v-2b3d4891><code data-v-2b3d4891>{ ok, enabled, sent, error }</code>；发送一条测试通知并返回结果。</td></tr></tbody></table></div>',3))]),t("section",yt,[d[23]||(d[23]=t("h2",null,"其他接入：站内通知 API",-1)),d[24]||(d[24]=t("p",null,[e(" 二次开发可以直接读取站内通知，不必依赖 Webhook。所有接口都需要登录态 "),t("code",null,"Authorization: Bearer <token>"),e("，前缀为 "),t("code",null,"/api/v1"),e("。 ")],-1)),o(s,{label:"curl",code:Dt}),d[25]||(d[25]=v('<div class="scroll" data-v-2b3d4891><table class="wiki-table" data-v-2b3d4891><thead data-v-2b3d4891><tr data-v-2b3d4891><th data-v-2b3d4891>接口</th><th data-v-2b3d4891>说明</th></tr></thead><tbody data-v-2b3d4891><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>GET /notifications?limit=50</code></td><td data-v-2b3d4891>返回 <code data-v-2b3d4891>{ items, unread }</code>，<code data-v-2b3d4891>items</code> 为当前用户通知，按时间倒序。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>POST /notifications/read</code></td><td data-v-2b3d4891>请求体 <code data-v-2b3d4891>{ &quot;ids&quot;: [123] }</code> 标记指定通知已读，或 <code data-v-2b3d4891>{ &quot;all&quot;: true }</code> 全部已读；返回 <code data-v-2b3d4891>{ updated }</code>。</td></tr></tbody></table></div><p data-v-2b3d4891> 单条通知的类型为 <code data-v-2b3d4891>UserNotification</code>（定义在 <code data-v-2b3d4891>frontend/src/api/types.ts</code>），主要字段： <code data-v-2b3d4891>id</code>、<code data-v-2b3d4891>kind</code>、<code data-v-2b3d4891>severity</code>、<code data-v-2b3d4891>title</code>、<code data-v-2b3d4891>body</code>、 <code data-v-2b3d4891>target_type</code>、<code data-v-2b3d4891>target_id</code>、<code data-v-2b3d4891>link_path</code>、<code data-v-2b3d4891>state</code>、 <code data-v-2b3d4891>created_at</code>、<code data-v-2b3d4891>read_at</code>。 </p>',2))]),t("section",_t,[t("div",St,[d[26]||(d[26]=t("h2",{style:{margin:"0"}},"数据库（PostgreSQL）",-1)),t("button",{class:"small",type:"button","data-testid":"db-status-refresh",disabled:S.value,onClick:x},i(S.value?"刷新中…":"刷新"),9,Ot)]),d[33]||(d[33]=t("p",{class:"muted"},[e(" 默认继续使用内置 SQLite（"),t("code",null,"orbit.db"),e("），无需任何配置。需要多实例并发、更大数据量或集中备份时， 可切换到 PostgreSQL。切换只影响服务端存储，页面与接口保持不变。 ")],-1)),t("div",ft,[S.value&&!g.value&&!O.value?(l(),b("div",Tt," 正在读取当前数据库… ")):y("",!0),O.value?(l(),b("div",Lt,[t("span",null,"数据库信息读取失败："+i(O.value),1),t("button",{class:"small",type:"button","data-testid":"db-status-retry",onClick:x},"重试")])):y("",!0),g.value?(l(),b(f,{key:2},[t("div",Et,[t("div",null,[d[27]||(d[27]=t("span",{class:"muted"},"数据库类型",-1)),t("b",null,[t("span",{class:A(["tag",_.value==="postgresql"?"run":"gray"]),"data-testid":"db-dialect"},i(D.value),3)])]),t("div",null,[d[28]||(d[28]=t("span",{class:"muted"},"驱动",-1)),t("b",Bt,i(g.value.driver||"未知"),1)]),t("div",null,[d[29]||(d[29]=t("span",{class:"muted"},"版本",-1)),t("b",Rt,i(g.value.version||"未知"),1)]),t("div",null,[d[30]||(d[30]=t("span",{class:"muted"},"当前库名",-1)),t("b",xt,i(g.value.database||"未知"),1)])]),_.value==="sqlite"?(l(),b("p",At,[...d[31]||(d[31]=[e(" 当前为默认 SQLite 存储，数据在本地 ",-1),t("code",null,"orbit.db",-1),e("。要切换到 PostgreSQL，请先按下方步骤完成备份与 迁移演练，再设置 ",-1),t("code",null,"ORBIT_DATABASE_URL",-1),e(" 并重启服务；确认迁移成功前不要删除 SQLite 文件。 ",-1)])])):_.value==="postgresql"?(l(),b("p",It," 当前已连接 PostgreSQL。迁移或回退后点「刷新」即可确认结果；版本显示「未知」表示服务端未能读取版本信息， 不影响连接与读写。 ")):(l(),b("p",Pt,[...d[32]||(d[32]=[e(" 未能识别数据库类型，请检查服务端 ",-1),t("code",null,"ORBIT_DATABASE_URL",-1),e(" 配置与后端日志。 ",-1)])]))],64)):y("",!0)]),d[34]||(d[34]=t("h3",null,"1. 切换到 PostgreSQL",-1)),d[35]||(d[35]=t("p",null,[t("b",null,"默认仍是 SQLite"),e("：不设置 "),t("code",null,"ORBIT_DATABASE_URL"),e(" 时，Orbit 继续使用 "),t("code",null,"sqlite:///./orbit.db"),e("，已有部署无需改动。确认切换后，先停止 Orbit 服务并备份 "),t("code",null,"orbit.db"),e("，再设置环境变量并重启。 ")],-1)),o(s,{label:"环境变量",code:Ct}),d[36]||(d[36]=t("p",null,[e(" 仓库根目录提供了 "),t("code",null,"docker-compose.postgres.yml"),e("（PostgreSQL 18，映射端口 "),t("code",null,"15433"),e("）： ")],-1)),o(s,{label:"docker compose",code:Yt}),d[37]||(d[37]=v('<ul class="wiki-list" data-v-2b3d4891><li data-v-2b3d4891><b data-v-2b3d4891>先备份</b>：停服后复制 <code data-v-2b3d4891>orbit.db</code> 及同目录的 <code data-v-2b3d4891>orbit.db-wal</code> / <code data-v-2b3d4891>orbit.db-shm</code>，确认备份可读再继续。 </li><li data-v-2b3d4891><b data-v-2b3d4891>健康检查</b>：<code data-v-2b3d4891>ps</code> 中数据库服务显示 <code data-v-2b3d4891>healthy</code>（或日志出现 <code data-v-2b3d4891>database system is ready to accept connections</code>）后再启动 Orbit；首次初始化数据目录 可能需要几十秒。 </li><li data-v-2b3d4891><b data-v-2b3d4891>端口冲突</b>：<code data-v-2b3d4891>15433</code> 被占用时修改 compose 的端口映射，并同步修改 <code data-v-2b3d4891>ORBIT_DATABASE_URL</code> 中的端口。 </li></ul><h3 data-v-2b3d4891>2. 数据迁移</h3><p data-v-2b3d4891> 迁移脚本按表读取 SQLite、写入 PostgreSQL，并逐表打印行数。先用 <code data-v-2b3d4891>--dry-run</code> 演练， 确认表清单与行数无误，再执行正式迁移；<code data-v-2b3d4891>--truncate</code> 会先清空目标库同名表， 适合首次切换或重复演练。 </p>',3)),o(s,{label:"迁移脚本",code:Kt}),d[38]||(d[38]=v('<ul class="wiki-list" data-v-2b3d4891><li data-v-2b3d4891><b data-v-2b3d4891>先演练</b>：<code data-v-2b3d4891>--dry-run</code> 只读 SQLite 并输出逐表行数，不会写入 PostgreSQL。</li><li data-v-2b3d4891><b data-v-2b3d4891>清空目标</b>：<code data-v-2b3d4891>--truncate</code> 在写入前清空目标表，避免主键冲突；目标库有真实数据时不要加。</li><li data-v-2b3d4891><b data-v-2b3d4891>逐表行数</b>：脚本对每张表输出 <code data-v-2b3d4891>source</code> / <code data-v-2b3d4891>target</code> 行数，两者一致才算完成。</li><li data-v-2b3d4891><b data-v-2b3d4891>序列重置</b>：迁移后脚本按各表最大 <code data-v-2b3d4891>id</code> 重置 PostgreSQL 自增序列，避免新写入撞上已有主键； 可查 <code data-v-2b3d4891>pg_sequences</code> 抽查 <code data-v-2b3d4891>last_value</code>。 </li></ul><p data-v-2b3d4891>迁移完成后重启 Orbit（<code data-v-2b3d4891>ORBIT_DATABASE_URL</code> 指向同一个 PostgreSQL），再按下面步骤验证：</p>',2)),o(s,{label:"迁移后验证",code:Ft}),d[39]||(d[39]=t("h3",null,"3. 回退到 SQLite",-1)),d[40]||(d[40]=t("p",null,[e(" 回退只需把 "),t("code",null,"ORBIT_DATABASE_URL"),e(" 改回 "),t("code",null,"sqlite:///./orbit.db"),e(" （或直接删除该变量，默认值相同）并重启服务。切换期间 SQLite 文件不会被改写，回退后看到的是切换前的数据； 切换后在 PostgreSQL 里新增的数据不会自动回灌，需要保留时请先导出。 ")],-1)),o(s,{label:"回退",code:$t}),d[41]||(d[41]=v('<h3 data-v-2b3d4891>4. 注意事项</h3><ul class="wiki-list" data-v-2b3d4891><li data-v-2b3d4891><b data-v-2b3d4891>先备份再操作</b>：SQLite 停服后复制文件；PostgreSQL 用 <code data-v-2b3d4891>pg_dump</code> 定期备份， 并在迁移前额外打一份快照。 </li><li data-v-2b3d4891><b data-v-2b3d4891>停服迁移</b>：迁移期间停止 Orbit，避免切换过程中新写入只落在 SQLite 而丢失； 迁移完成、验证行数后再用 PostgreSQL 启动。 </li><li data-v-2b3d4891><b data-v-2b3d4891>连接池</b>：PostgreSQL 建议开启 <code data-v-2b3d4891>pool_pre_ping</code>，数据库重启或空闲连接被回收后自动重连； <code data-v-2b3d4891>pool_size</code> / <code data-v-2b3d4891>max_overflow</code> / <code data-v-2b3d4891>pool_recycle</code> 按并发与数据库连接上限调整。 </li><li data-v-2b3d4891><b data-v-2b3d4891>长事务与锁</b>：<code data-v-2b3d4891>--truncate</code> 会对目标表加锁，迁移期间不要有其他写入；应用侧避免长事务， 必要时设置 <code data-v-2b3d4891>statement_timeout</code> 与 <code data-v-2b3d4891>idle_in_transaction_session_timeout</code>。 </li><li data-v-2b3d4891><b data-v-2b3d4891>备份策略</b>：至少每日一次全量备份并保留多份，定期做恢复演练；备份文件与数据库不要放在同一块磁盘。 </li></ul>',2)),o(s,{label:"备份与恢复",code:jt}),d[42]||(d[42]=t("p",{class:"muted"},[e(" 当前数据库信息由需登录的 "),t("code",null,"GET /system/database"),e(" 提供，返回 "),t("code",null,"{ dialect, driver, version, database }"),e("；"),t("code",null,"version"),e(" 获取失败时为 "),t("code",null,"null"),e("，页面显示「未知」。 ")],-1))]),t("section",qt,[d[43]||(d[43]=v('<h2 data-v-2b3d4891>环境升级指南</h2><p class="muted" data-v-2b3d4891> 适用于已在本机或服务器跑起来的 Orbit：把代码与依赖升级到当前 <code data-v-2b3d4891>main</code>，再按需决定继续使用 SQLite 还是切换到 PostgreSQL。全程不需要重新构建前端——<code data-v-2b3d4891>frontend/dist</code> 是随仓库提交的产物，拉取代码后即更新。 </p><h3 data-v-2b3d4891>升级前</h3><ul class="wiki-list" data-v-2b3d4891><li data-v-2b3d4891><b data-v-2b3d4891>备份数据库</b>：停止 Orbit 后备份 <code data-v-2b3d4891>backend/orbit.db</code>，连同同目录的 <code data-v-2b3d4891>orbit.db-wal</code> / <code data-v-2b3d4891>orbit.db-shm</code> 一起复制；确认备份可读再继续。 </li><li data-v-2b3d4891><b data-v-2b3d4891>记录当前版本</b>：在仓库根目录执行 <code data-v-2b3d4891>git rev-parse --short HEAD</code>，出问题时便于对照与回退。 </li><li data-v-2b3d4891><b data-v-2b3d4891>确认没有正在运行的关键实验</b>：升级需要重启服务，运行中的实验会中断；等实验结束或先暂停调度。 </li></ul>',4)),o(s,{label:"升级前备份",code:zt}),d[44]||(d[44]=t("h3",null,"第 1 步：拉取代码",-1)),d[45]||(d[45]=t("p",null,[e(" 在仓库根目录执行 "),t("code",null,"git pull --ff-only origin main"),e("。若提示本地有未提交改动，先提交、 暂存或还原后再拉取，不要强行覆盖。拉取完成后 "),t("code",null,"frontend/dist"),e(" 已随代码更新， "),t("b",null,[e("无需执行 "),t("code",null,"npm run build")]),e("。 ")],-1)),o(s,{label:"拉取代码",code:Mt}),d[46]||(d[46]=t("h3",null,"第 2 步：更新后端依赖",-1)),d[47]||(d[47]=t("p",null,[e(" 本次新增了 PostgreSQL 驱动 "),t("code",null,"psycopg[binary]>=3.2"),e("（声明在 "),t("code",null,"backend/pyproject.toml"),e("）。在仓库根目录用后端虚拟环境的 Python 安装一次即可， 之后升级不必重复。 ")],-1)),o(s,{label:"更新依赖",code:Vt}),d[48]||(d[48]=t("h3",null,"第 3 步 A：继续用 SQLite（最小升级）",-1)),d[49]||(d[49]=t("p",null,[e(" 不做任何数据库配置时，Orbit 仍使用 "),t("code",null,"sqlite:///./orbit.db"),e("（位于 "),t("code",null,"backend"),e(" 目录）， 数据与升级前完全一致。直接用原来的方式重启服务，然后确认 "),t("code",null,"/healthz"),e(" 与页面正常即可。 ")],-1)),o(s,{label:"最小升级",code:Gt}),d[50]||(d[50]=v("<h3 data-v-2b3d4891>第 3 步 B：切换到 PostgreSQL</h3><p data-v-2b3d4891> 需要多实例并发、更大数据量或集中备份时再切换。切换只影响服务端存储，页面与接口保持不变； 确认迁移成功前不要删除 SQLite 文件。 </p><h4 data-v-2b3d4891>B-1. 启动 PostgreSQL</h4><p data-v-2b3d4891> 先安装 Docker（如未安装）。仓库根目录提供了 <code data-v-2b3d4891>docker-compose.postgres.yml</code>：项目名 <code data-v-2b3d4891>orbit</code>、容器 <code data-v-2b3d4891>orbit-postgres</code>、数据卷 <code data-v-2b3d4891>orbit_pg_data</code>、 端口 <code data-v-2b3d4891>15433</code>，用户 / 密码 / 库名均为 <code data-v-2b3d4891>orbit</code>。 </p>",4)),o(s,{label:"启动 PostgreSQL",code:Jt}),d[51]||(d[51]=t("h4",null,"B-2. 停止 Orbit 服务",-1)),d[52]||(d[52]=t("p",null,"迁移期间必须停服，避免新写入只落在 SQLite 而在切换后丢失。",-1)),d[53]||(d[53]=t("h4",null,"B-3. 备份并复制 SQLite",-1)),d[54]||(d[54]=t("p",null,[e(" 在 "),t("code",null,"backend"),e(" 目录执行下面的 Python backup 一行命令，生成一份一致的副本供迁移使用 （Windows / macOS / Linux 通用，无需安装 "),t("code",null,"sqlite3"),e(" 命令行工具）。 ")],-1)),o(s,{label:"复制 SQLite",code:Xt}),d[55]||(d[55]=t("h4",null,"B-4. 初始化目标表结构",-1)),d[56]||(d[56]=t("p",null,[e("目标表需先建好，迁移脚本只负责写数据。在 "),t("code",null,"backend"),e(" 目录执行：")],-1)),o(s,{label:"初始化表结构",code:Zt}),d[57]||(d[57]=t("h4",null,"B-5. 迁移数据",-1)),d[58]||(d[58]=t("p",null,[e(" 先 "),t("code",null,"--dry-run"),e(" 演练，确认表清单与行数无误；再执行正式迁移，"),t("code",null,"--truncate"),e(" 会先清空目标库同名表，避免主键冲突。脚本逐表输出 "),t("code",null,"source"),e(" / "),t("code",null,"target"),e(" 行数， 完成后按各表最大 "),t("code",null,"id"),e(" 重置 PostgreSQL 自增序列。 ")],-1)),o(s,{label:"迁移数据",code:td}),d[59]||(d[59]=t("h4",null,"B-6. 设置环境变量并重启",-1)),d[60]||(d[60]=t("p",null,[e(" 把 "),t("code",null,"ORBIT_DATABASE_URL"),e(" 指向同一个 PostgreSQL，再用原来的方式启动服务。Windows 的计划任务 / 启动脚本、macOS/Linux 的 systemd 或 shell 都要写到实际启动进程的那一层。 ")],-1)),o(s,{label:"环境变量",code:dd}),d[61]||(d[61]=t("h4",null,"B-7. 验证",-1)),d[62]||(d[62]=t("p",null,[e(" 登录后请求 "),t("code",null,"GET /api/v1/system/database"),e("，返回 "),t("code",null,"dialect"),e(" 为 "),t("code",null,"postgresql"),e(" 即切换成功；也可以直接刷新本页上方「数据库」卡片查看。最后对比迁移输出的 逐表行数，确认与 SQLite 一致。 ")],-1)),o(s,{label:"迁移后验证",code:ed}),d[63]||(d[63]=t("h3",null,"回退",-1)),d[64]||(d[64]=t("p",null,[e(" 回退只需删掉 "),t("code",null,"ORBIT_DATABASE_URL"),e("（或改回 "),t("code",null,"sqlite:///./orbit.db"),e("）并重启服务， SQLite 文件仍保留切换前的数据。注意："),t("b",null,"切换后写入 PostgreSQL 的新数据不会自动回到 SQLite"),e("， 需要保留时先导出。 ")],-1)),o(s,{label:"回退",code:ad}),d[65]||(d[65]=v('<h3 data-v-2b3d4891>升级后检查清单</h3><div class="scroll" data-v-2b3d4891><table class="wiki-table" data-v-2b3d4891><thead data-v-2b3d4891><tr data-v-2b3d4891><th data-v-2b3d4891>检查项</th><th data-v-2b3d4891>预期</th></tr></thead><tbody data-v-2b3d4891><tr data-v-2b3d4891><td data-v-2b3d4891>版本页与通知铃铛</td><td data-v-2b3d4891>能正常打开，版本号与 <code data-v-2b3d4891>git rev-parse --short HEAD</code> 一致，未读徽标正常。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891>数据库卡片</td><td data-v-2b3d4891>本页「数据库」卡片显示 SQLite 或 PostgreSQL，与当前配置一致。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891><code data-v-2b3d4891>/healthz</code></td><td data-v-2b3d4891>返回 200 与健康状态。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891>最近实验与对话</td><td data-v-2b3d4891>列表、详情与历史消息均可打开，数据没有缺失。</td></tr><tr data-v-2b3d4891><td data-v-2b3d4891>通知 Webhook</td><td data-v-2b3d4891>原已启用的 Webhook 仍为「已启用」，可点「发送测试通知」确认外发链路。</td></tr></tbody></table></div><h3 data-v-2b3d4891>跨平台注意</h3><ul class="wiki-list" data-v-2b3d4891><li data-v-2b3d4891><b data-v-2b3d4891>Windows</b>：环境变量要写在计划任务实际执行的启动脚本里（<code data-v-2b3d4891>$env:ORBIT_DATABASE_URL = ...</code>）， 在交互式 PowerShell 里临时设置不会传递到已注册的计划任务。 </li><li data-v-2b3d4891><b data-v-2b3d4891>macOS / Linux</b>：systemd 服务用 <code data-v-2b3d4891>Environment=ORBIT_DATABASE_URL=...</code>； 也可以写进项目根目录的 <code data-v-2b3d4891>.env</code>，但<b data-v-2b3d4891>不要提交</b>（已被 <code data-v-2b3d4891>.gitignore</code> 忽略）。 </li><li data-v-2b3d4891><b data-v-2b3d4891>Docker 不可用</b>：也可以连接已有的 PostgreSQL，只需把 <code data-v-2b3d4891>ORBIT_DATABASE_URL</code> 指向对应实例，并同样先建表、再迁移。 </li><li data-v-2b3d4891><b data-v-2b3d4891>端口冲突</b>：<code data-v-2b3d4891>15433</code> 被占用时修改 compose 的端口映射，并同步修改 <code data-v-2b3d4891>ORBIT_DATABASE_URL</code> 中的端口。 </li></ul>',4))])]))}}),id=w(od,[["__scopeId","data-v-2b3d4891"]]);export{id as default};
