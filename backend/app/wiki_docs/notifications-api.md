<!-- title: 站内通知 API | section: notifications-api | summary: Orbit 站内通知 API 接入说明：GET /notifications 与 POST /notifications/read，需登录 Bearer 令牌 -->
# 其他接入：站内通知 API

二次开发可以直接读取站内通知，不必依赖 Webhook。所有接口都需要登录态 `Authorization: Bearer <token>`，前缀为 `/api/v1`。

## 接口清单

| 接口 | 说明 |
|------|------|
| `GET /notifications?limit=50` | 返回 `{ items, unread }`，`items` 为当前用户通知，按时间倒序。 |
| `POST /notifications/read` | 请求体 `{ "ids": [123] }` 标记指定通知已读，或 `{ "all": true }` 全部已读；返回 `{ updated }`。 |

## 单条通知字段

单条通知的类型为 `UserNotification`（定义在 `frontend/src/api/types.ts`），主要字段：

- `id`
- `kind`
- `severity`
- `title`
- `body`
- `target_type`
- `target_id`
- `link_path`
- `state`
- `created_at`
- `read_at`
