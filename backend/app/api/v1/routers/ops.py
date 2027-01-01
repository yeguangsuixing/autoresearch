"""运维平台与系统级搜索配置（/ops/*）。

由 ``app/api/v1/routes.py`` 按领域拆分而来；URL、方法、请求模型与响应结构保持不变。
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_db
from app.models import (
    AuditLog,
    User,
)
from app.services import ops

router = APIRouter()


class SearchConfigUpdateBody(BaseModel):
    # 校验放在服务层（web_search.plan_search_config_update）：空 / 省略 api_key 保留原值，clear_api_key=true 清空
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    clear_api_key: bool | None = None
    timeout_seconds: float | None = None
    allow_private: bool | None = None


class SearchConfigTestBody(BaseModel):
    # 字段均可选：省略用已保存 / 环境生效配置；api_key 为空用已保存的 api_key
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    query: str | None = None


# ---------- ops platform（运维平台） ----------


@router.get("/ops/overview")
def ops_overview(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """运维平台总览：后台任务计数、24 小时事件统计、最近事件与错误、服务与后台任务状态。"""
    ops.require_ops_admin(user)
    return ops.ops_overview(
        db, user, getattr(request.app.state, "settings", None),
        scheduler=getattr(request.app.state, "scheduler", None),
    )


@router.get("/ops/events")
def ops_events(
    category: str | None = None,
    status: str | None = None,
    project_id: int | None = None,
    goal_id: int | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """运维事件审计列表：按租户隔离，支持类别 / 状态 / 项目 / 目标 / 关键字与分页。"""
    ops.require_ops_admin(user)
    return ops.list_events(
        db, user, category=category, status=status, project_id=project_id, goal_id=goal_id,
        q=q, limit=limit, offset=offset,
    )


def _ops_search_config_ret(request: Request, db: Session, user: User) -> dict:
    from app.services import web_search as web_search_svc

    settings = request.app.state.settings
    return web_search_svc.system_config_dto(db, settings, getattr(settings, "fernet_secret", None))


# ---------- ops search config（运维平台 → 系统设置：网络搜索配置） ----------


@router.get("/ops/search-config")
def ops_get_search_config(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """系统级网络搜索配置（生效值 = SystemSetting 覆盖优先，未设置回退环境变量）。绝不返回 api_key 明文。"""
    ops.require_ops_admin(user)
    return _ops_search_config_ret(request, db, user)


@router.put("/ops/search-config")
def ops_put_search_config(body: SearchConfigUpdateBody, request: Request,
                          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """保存系统级网络搜索配置到 SystemSetting 并即时生效（清空结果缓存）。

    空 / 省略 api_key 保留原值；clear_api_key=true 清空；provider 只允许 "" / searxng / tavily / brave；
    searxng 需合法 http/https base_url；timeout_seconds 1–120。审计日志只记录字段摘要，不含密钥。
    """
    from app.services import web_search as web_search_svc

    ops.require_ops_admin(user)
    settings = request.app.state.settings
    secret = getattr(settings, "fernet_secret", None)
    payload = body.model_dump(exclude_unset=True)
    try:
        plan = web_search_svc.plan_search_config_update(db, payload, settings, secret)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc))
    patch = plan["patch"]
    for key, value in patch.items():
        web_search_svc.set_system_setting(db, key, value, user_id=user.id, secret=secret)
    db.add(AuditLog(
        firm_id=user.firm_id, user_id=user.id, action="ops.search_config.update",
        detail={
            "keys": sorted(patch.keys()),
            "provider": plan["effective"]["provider"],
            "base_url": plan["effective"]["base_url"],
            "timeout_seconds": plan["effective"]["timeout_seconds"],
            "allow_private": bool(plan["effective"]["allow_private"]),
            "api_key_changed": web_search_svc.KEY_SEARCH_API_KEY in patch,
            "api_key_cleared": patch.get(web_search_svc.KEY_SEARCH_API_KEY) == "" and web_search_svc.KEY_SEARCH_API_KEY in patch,
            "api_key_set": bool(plan["effective"]["api_key"]),
        },
    ))
    db.commit()
    web_search_svc.clear_cache()
    return _ops_search_config_ret(request, db, user)


@router.delete("/ops/search-config")
def ops_delete_search_config(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """清除系统搜索配置覆盖（回退环境变量 Settings），清空搜索缓存后返回生效结果。"""
    from app.services import web_search as web_search_svc

    ops.require_ops_admin(user)
    cleared = web_search_svc.clear_system_search_config(db)
    db.add(AuditLog(firm_id=user.firm_id, user_id=user.id, action="ops.search_config.reset",
                    detail={"cleared": cleared}))
    db.commit()
    web_search_svc.clear_cache()
    return _ops_search_config_ret(request, db, user)


@router.post("/ops/search-config/test")
def ops_test_search_config(request: Request, body: SearchConfigTestBody | None = None,
                           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """用当前生效配置（或本次临时填写的 provider / base_url / api_key）执行一次搜索测试，不落库、不写缓存。

    失败也返回 200 + ok=False，消息不含 api_key。
    """
    from app.services import web_search as web_search_svc

    ops.require_ops_admin(user)
    settings = request.app.state.settings
    payload = body.model_dump(exclude_unset=True) if body is not None else {}
    return web_search_svc.test_search_config(
        payload, db, settings,
        transport=getattr(request.app.state, "web_transport", None),
        secret=getattr(settings, "fernet_secret", None),
    )


@router.get("/ops/search-config/intranet-sites")
def ops_list_intranet_sites(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """只读列出全部用户配置的内网站点摘要（跨用户，不含任何凭据值）；不提供增删改。"""
    from app.services import web_search as web_search_svc

    ops.require_ops_admin(user)
    secret = getattr(request.app.state.settings, "fernet_secret", None)
    return {"sites": web_search_svc.admin_intranet_sites(db, secret)}


# ---------- evolution proposals（RSI P1/P2/P3：自进化提案与补丁验证） ----------


@router.get("/ops/usage")
def ops_usage_stats(
    user_id: int | None = None,
    scope_type: str | None = None,
    scope_id: int | None = None,
    kind: str | None = None,
    model: str | None = None,
    goal_id: int | None = None,
    project_id: int | None = None,
    tool_name: str | None = None,
    status: str | None = None,
    since: str | None = None,
    until: str | None = None,
    group_by: str | None = None,
    time_bucket: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """多维 LLM token 用量与成本统计（运维/管理员）。

    可按 user/scope_type/kind/model/goal/project/tool_name/status 过滤，
    指定时间范围（since/until，ISO 格式），并用 group_by（逗号分隔，如
    "model,kind"）与 time_bucket（hour/day/week/month）做分组聚合。
    平台管理员可见全部；企业管理员仅见本企业数据。
    """
    ops.require_ops_admin(user)
    from datetime import datetime as dt

    from app.services import usage_ledger

    since_dt = dt.fromisoformat(since) if since else None
    until_dt = dt.fromisoformat(until) if until else None
    group_dims = [g.strip() for g in (group_by or "").split(",") if g.strip()]
    if user.role != "platform_admin" and not getattr(user, "is_platform_admin", False):
        # 企业管理员按本企业过滤
        return usage_ledger.aggregate_usage(
            db, firm_id=user.firm_id, user_id=user_id, scope_type=scope_type,
            scope_id=scope_id, kind=kind, model=model, goal_id=goal_id,
            project_id=project_id, tool_name=tool_name, status=status,
            since=since_dt, until=until_dt, group_by=group_dims, time_bucket=time_bucket,
        )
    return usage_ledger.aggregate_usage(
        db, user_id=user_id, scope_type=scope_type, scope_id=scope_id,
        kind=kind, model=model, goal_id=goal_id, project_id=project_id,
        tool_name=tool_name, status=status, since=since_dt, until=until_dt,
        group_by=group_dims, time_bucket=time_bucket,
    )


@router.get("/ops/gpu/live")
def ops_gpu_live(request: Request, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """实时 GPU 利用率：平台管理员看全部训练环境，企业管理员看本企业。"""
    ops.require_ops_admin(user)
    from app.services import gpu_stats

    firm_id = None if ops._is_platform_admin(user) else user.firm_id
    return {"envs": gpu_stats.live_usage_for_firm(
        db, firm_id=firm_id, secret=request.app.state.settings.fernet_secret,
    )}


@router.get("/ops/gpu/hours")
def ops_gpu_hours(
    since: str | None = None,
    until: str | None = None,
    group_by: str = "day",
    project_id: int | None = None,
    goal_id: int | None = None,
    env_id: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """GPU·小时统计（按天 / 项目 / 目标 / 环境分组）。"""
    ops.require_ops_admin(user)
    from datetime import datetime as dt

    from app.services import gpu_stats

    since_dt = dt.fromisoformat(since) if since else None
    until_dt = dt.fromisoformat(until) if until else None
    firm_id = None if ops._is_platform_admin(user) else user.firm_id
    return gpu_stats.gpu_hours_stats(
        db, firm_id=firm_id, since=since_dt, until=until_dt, group_by=group_by,
        project_id=project_id, goal_id=goal_id, env_id=env_id,
    )


# ---------- 数据库运维（/ops/database/*） ----------


class DbCleanupBody(BaseModel):
    days: int = 30
    dry_run: bool = False


@router.get("/ops/database/stats")
def ops_database_stats(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """数据库空间组成：总体大小、每表行数/占用、业务域聚合。"""
    from app.services.db_admin import table_stats

    ops.require_ops_admin(user)
    return table_stats(db)


@router.get("/ops/database/growth")
def ops_database_growth(
    days: int = 14,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """核心大表按天的行数增长（近 N 天）。"""
    from app.services.db_admin import growth_trend

    ops.require_ops_admin(user)
    return growth_trend(db, days)


@router.post("/ops/database/cleanup")
def ops_database_cleanup(
    body: DbCleanupBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按保留策略清理历史数据（仅平台管理员）。dry_run=true 仅统计。"""
    from app.services.db_admin import cleanup

    ops.require_ops_admin(user)
    return cleanup(db, user, days=body.days, dry_run=body.dry_run)


@router.post("/ops/database/vacuum")
def ops_database_vacuum(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """SQLite VACUUM 回收空闲页（仅平台管理员）。"""
    from app.services.db_admin import vacuum

    ops.require_ops_admin(user)
    return vacuum(db, user)


@router.get("/ops/database/tables")
def ops_database_tables(
    user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    """逐表行数/占用（含 Schema 字段名供前端下钻）。"""
    from app.services.db_admin import table_stats

    ops.require_ops_admin(user)
    return table_stats(db)
