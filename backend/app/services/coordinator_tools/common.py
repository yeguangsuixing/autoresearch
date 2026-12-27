"""协调者工具通用辅助：文本截断与所有者指令意图解析。"""
import re


def _clip_chars(text: str, limit: int) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[: max(0, limit - 1)] + "…"


STOP_VERBS = ("停止", "停掉", "停了", "中断", "终止", "停下")
RELEASE_VERBS = (
    "解冻", "释放", "解除冻结", "不冻结", "取消冻结", "解除占用", "解封",
    "恢复派发", "继续派", "可以派", "恢复派", "放开",
)
FREEZE_VERBS = (
    "冻结", "冻住", "停用", "暂停派发", "别再派发", "别派", "先不派", "先别派",
    "留着别派", "暂时不用", "先不启用",
)
_FREEZE_NEGATION = re.compile(r"(?:不要|别|不必|无需|先别|暂不|取消|不能|禁止)[^,，。；;！!]{0,8}(?:冻结|停用|暂停派发)")
_STOP_NEGATION = re.compile(r"(?:不要|别|不必|无需|先别|暂不|取消|不能|禁止)[^,，。；;！!]{0,8}(?:停止|停掉|停了|中断|终止|停下)")
_RELEASE_NEGATION = re.compile(r"(?:不要|别|不必|无需|先别|暂不|取消|不能|禁止)[^,，。；;！!]{0,8}(?:解冻|释放|解除)")
_INQUIRY = ("为什么", "为何", "是否", "怎么会", "怎么回事")


def _split_clauses(text: str) -> list[str]:
    parts = re.split(r"[\n。；;！!]", text)
    return [p.strip(" ,，、") for p in parts if p.strip(" ,，、")]


def _serial_re(serial: int) -> re.Pattern:
    return re.compile(rf"(?:实验|编号|第)?[#＃]?0*{serial}(?![0-9])(?:个|号)?(?:实验)?")


def _slot_re(slot: int) -> re.Pattern:
    return re.compile(rf"(?:槽位|设备|第)0*{slot}(?![0-9])(?:个)?(?:槽位|设备)?")


def _clause_allows(clause: str, *, verbs: tuple[str, ...], negative: re.Pattern, targets: list[re.Pattern]) -> bool:
    if not clause or "？" in clause or "?" in clause:
        return False
    if any(q in clause for q in _INQUIRY):
        return False
    if not any(v in clause for v in verbs):
        return False
    if not any(t.search(clause) for t in targets):
        return False
    return not negative.search(clause)


def _owner_said_stop(instruction: str, serial: int) -> bool:
    """所有者消息里出现明确的停止 #N 指令即可（支持多行、一条消息里多个实验）。"""
    text = re.sub(r"[ \t\u3000]", "", instruction or "")
    if not text:
        return False
    targets = [_serial_re(serial)]
    return any(
        _clause_allows(c, verbs=STOP_VERBS, negative=_STOP_NEGATION, targets=targets)
        for c in _split_clauses(text)
    )


def _clause_is_request(clause: str, *, verbs: tuple[str, ...], negative: re.Pattern) -> bool:
    """子句是否表达了对应动作的请求：含动作动词、不是问句、不含否定。"""
    if not clause or "？" in clause or "?" in clause:
        return False
    if any(q in clause for q in _INQUIRY):
        return False
    if not any(v in clause for v in verbs):
        return False
    return not negative.search(clause)


def _clause_numbers(clause: str) -> set[int]:
    return {int(n) for n in re.findall(r"\d+", clause)}


def _owner_expressed(instruction: str, *, verbs: tuple[str, ...], negative: re.Pattern, wanted: set[int]) -> bool:
    """自然人说话就执行：子句里有明确序号时要求与目标对齐；没有任何序号时按意图执行。

    自动轮次（instruction 为空）不会命中，避免模型自行冻结/解冻。
    """
    text = re.sub(r"[ \t\u3000]", "", instruction or "")
    if not text:
        return False
    wanted = {n for n in wanted if n}
    for clause in _split_clauses(text):
        if not _clause_is_request(clause, verbs=verbs, negative=negative):
            continue
        nums = _clause_numbers(clause)
        if not nums:
            return True
        if nums & wanted:
            return True
    return False


def _owner_said_freeze(instruction: str, serial: int, slot: int) -> bool:
    return _owner_expressed(
        instruction, verbs=FREEZE_VERBS, negative=_FREEZE_NEGATION, wanted={slot, serial},
    )


def _owner_said_release(instruction: str, serial: int, slot: int) -> bool:
    return _owner_expressed(
        instruction, verbs=RELEASE_VERBS, negative=_RELEASE_NEGATION, wanted={slot, serial},
    )
