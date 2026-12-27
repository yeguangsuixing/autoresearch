<!-- title: 概览 | section: overview | summary: Orbit 通知中心概览：站内通知与 Webhook 外发链路、严重度分级说明 -->
# 概览

**通知中心**统一承接实验失败、目标状态变化、调度异常、环境不可达等系统事件，并按严重度 `info` / `warning` / `critical` 分级。

## 站内通知（始终可用）

顶栏铃铛、未读徽标与通知面板由后端 `GET /notifications` 提供，无需任何额外配置，登录即可使用。

## Webhook（可选外发）

配置 `ORBIT_NOTIFY_WEBHOOK_URL` 后，达到最小级别的通知会以 `POST application/json` 推送到你的地址；未配置时只保留站内通知，不影响业务。

链路：业务事件 → 通知中心写入站内通知 → 达到 `ORBIT_NOTIFY_WEBHOOK_MIN_SEVERITY` 的通知 → POST 到 Webhook。
