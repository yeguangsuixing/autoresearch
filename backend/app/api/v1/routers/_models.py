"""跨 router 共用的请求模型（Pydantic BaseModel）。"""

from pydantic import BaseModel


class MessageBody(BaseModel):
    text: str
    goal_id: int | None = None
    # 可选：消息附件（先用 POST /api/v1/uploads 上传得到的附件 id）
    attachments: list[int] | None = None
    # 协调者消息：可选提问身份（回答 ask_user 时携带 pending_question.id）；不匹配当前待答 → 409
    question_id: str | None = None


class StopBody(BaseModel):
    """停止请求（协调者 / 草稿 / 模型训练专家 / 执行者 Agent 共用）：可选原因，空 body 也可调用。

    兼容最简 body {"reason": "..."}：reason 未给出时沿用 reason_code / reason_label / note。
    """

    reason: str | None = None
    reason_code: str | None = None
    reason_label: str | None = None
    note: str | None = None


class RowsBody(BaseModel):
    rows: list


class TestBody(BaseModel):
    name: str
    path: str
    description: str = ""
    kind: str = ""
    # 测试集统计元信息（可选，仅唤醒 / ASR 测试集使用）：
    # positive_count / duration_hours / word_count / char_count / noise / speaker
    meta: dict | None = None


class MCPHeaderBody(BaseModel):
    name: str
    value: str | None = ""
