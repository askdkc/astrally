"""Conservative preflight of a director's wording before creative dispatch.

This is not a natural-language interpreter or an approval authority. It spots
bounded high-risk speech acts and fails closed on the ambiguities it recognizes.
Only the exact supplied words may become the production task.
"""

from __future__ import annotations

import re
import unicodedata

OPERATIONS = ("auto", "diagnose", "line-art", "color", "animation", "movement", "rig", "replace", "production")

_EXPLANATION = re.compile(
    r"\b(?:explain|why|where|what|which|how)\b"
    r"|なぜ|なんで|どうやって|どうして|どこから|どこに|どっち|どちら|"
    r"説明(?:して|でき|出来|しろ|しな|してく)|教えて|のか[?？]?$"
)
_REVISION = re.compile(
    r"\b(?:fix|revise|redo|redraw|correct|rework|replace|change|update|remove|adjust)\b"
    r"|直して|直せ|修正|描き直|変えて|差し替|置き換|消して|減らして|増やして"
)
_QUESTION_WORD = re.compile(
    r"(?:^|[.,:;!?、。！？]\s*)(?:please\s+)?(?:explain\b|tell me\b|why\b|where\b|what\b|"
    r"which\b|how\b|can you (?:explain|tell me|identify|confirm)\b)"
    r"|なぜ|なんで|どうやって|どうして|どこから|どっち|どちら|説明(?:して|でき|出来|しろ)|教えて"
)
_QUESTION_DELIMITER = re.compile(r"[?？]")
_TARGET_POINTER = re.compile(
    r"\b(?:this|that|these|those|it|the same one)\b"
    r"|ここ|そこ|この|その|あの|こっち|そっち|前の|同じ箇所"
)
_LINE_ART = re.compile(r"線画|\b(?:line[ -]art|line drawing|inking)\b")
_REVIEW_FIRST = re.compile(
    r"まず|だけ|まで|先に|確認取|承認|\b(?:first|only|approval|before|until|sign[ -]off)\b"
)
_LINE_NOT_NEEDED = re.compile(
    r"線画(?:は|が|を)?(?:不要|いらな|要らな|スキップ)|\b(?:skip|no)\s+(?:the\s+)?line[ -]art\b"
)
_ACTION_AT_START = re.compile(
    r"^(?:(?:please|first)\s+)*(?:fix|revise|redo|correct|replace|create|draw|generate|show|render|"
    r"color|colour|animate|remove|adjust)\b"
)
_HAND_VISIBILITY = re.compile(
    r"\b(?:fingers?|digits?|thumbs?)\b|指(?:先|の|が|を|[0-9])|[0-9一二三四五六七八九十]+本"
)
_VISIBILITY = re.compile(r"\b(?:visible|show(?:ing)?|appears?|see|seen|exposed)\b|見え|出て|露出")
_UNRESOLVED = re.compile(
    r"^(?:fix|change|revise|redo|adjust|continue|do it|go ahead)[.!\s]*$"
    r"|^(?:直して|直せ|修正して|変えて|続けて|このまま進めて|いい感じにして)[。!！\s]*$"
)
_DEFECT_REPORT = re.compile(
    r"\b(?:looks? (?:wrong|broken|off)|(?:is|are) (?:broken|wrong|distorted)|"
    r"(?:penetrates|clips|floats|slides|teleports))\b|"
    r"破綻(?:している|してる|してます)|歪んでる|浮いてる|ずれてる|食い込んでる|おかしい|違和感"
)
_APPROVAL_ONLY = re.compile(
    r"^(?:(?:looks )?(?:good|ok(?:ay)?|yes)|いいね|これで[\s]*(?:ok|よい|いい)|承認|はい)[。.!！\s]*$"
)
_VISIBLE_ORDER = re.compile(
    r"(?:\b(?:show|expose|display|make)\b.{0,60}\b(?:fingers?|digits?|fingertips?)\b)"
    r"|(?:指|本).{0,30}(?:見せて|見えるように|出して|出せ|露出させ)"
)
_FOLLOW_INSTRUCTION = re.compile(r"(?:^|\b)(?:and then|then|instead)\b|その後|それから|次に|ついでに")
_EXACT_HOLD_STAGES = frozenset({"production", "color", "animation", "movement", "rig", "replace"})
_MAX_TASK = 32000


def _normalize(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_TASK:
        raise ValueError(f"{label} must be non-empty and at most {_MAX_TASK} characters")
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _is_diagnosis(text: str) -> bool:
    """Explanations and reported-observation questions are not changes."""
    if _QUESTION_WORD.search(text):
        return True
    if _QUESTION_DELIMITER.search(text):
        if _ACTION_AT_START.match(text):
            return False
        if re.match(r"^(?:can|could|would|will) you (?:fix|revise|redo|create|draw|show|render)\b", text):
            return False
        # A polite Japanese command like 直してくれる？ still names an action.
        if _REVISION.search(text) and not _EXPLANATION.search(text):
            return False
        return True
    return bool(_EXPLANATION.search(text) and not _REVISION.search(text)
                and not _ACTION_AT_START.match(text))


def _line_art_gate(text: str) -> bool:
    return bool(_LINE_ART.search(text) and _REVIEW_FIRST.search(text) and
                not _LINE_NOT_NEEDED.search(text))


def _question_result(reason: str, question: str, requested: str) -> dict:
    return dict(status="clarification_required", dispatch=False, reason=reason,
                question=question, requested_operation=requested)


def assess(task: str, *, operation: str = "auto", target: str | None = None,
           prior_task: str | None = None) -> dict:
    """Return dispatch disposition. No I/O, model call, or rewrite of task."""
    if operation not in OPERATIONS:
        raise ValueError("Unknown production operation")
    if target is not None and (not isinstance(target, str) or not target.strip() or len(target) > 200):
        raise ValueError("target must identify a cut, frame, or saved candidate (max 200 characters)")
    current = _normalize(task, "task")
    previous = _normalize(prior_task, "prior_task") if prior_task is not None else ""
    if _is_diagnosis(current):
        if operation in ("auto", "diagnose"):
            # Allow asking the calling host to explain, but do not send a
            # diagnostic question to an unrestricted creative subprocess.
            if not (_REVISION.search(current) and _FOLLOW_INSTRUCTION.search(current)):
                return dict(status="inspect_only", dispatch=False, reason="question_is_not_an_edit",
                            next_action="answer_from_evidence_without_editing")
        return _question_result("question_mixed_with_edit",
                                "先に原因を説明しますか。それとも、説明とは別にこの対象の修正まで進めますか？",
                                operation)
    if operation == "diagnose":
        return dict(status="inspect_only", dispatch=False, reason="explicit_read_only",
                    next_action="answer_from_evidence_without_editing")
    first_line = _line_art_gate(current)
    retained_line = _line_art_gate(previous)
    if (first_line or retained_line) and operation in _EXACT_HOLD_STAGES:
        return _question_result("line_art_approval_pending",
                                "対象の線画は承認済みですか？ 承認した版と、次に許可する工程を教えてもらえますか？",
                                operation)
    if (first_line and operation == "auto" and re.search(
            r"彩色|動画に反映|差し替|\b(?:colou?r|animate|replace)\b", current)):
        return _question_result("conflicting_review_scope",
                                "まず線画だけを確認しますか。それとも、確認後に別の工程を依頼しますか？",
                                operation)
    if retained_line and operation == "auto" and not first_line and not _LINE_ART.search(current):
        return _question_result("line_art_approval_pending",
                                "線画の確認だけを続けますか。それとも、承認した版の次工程を指定しますか？",
                                operation)
    if (_DEFECT_REPORT.search(current) and not _REVISION.search(current)
            and not _ACTION_AT_START.match(current)):
        return _question_result("reported_defect_has_no_edit",
                                "この不具合の原因確認だけですか。それとも、対象を指定して修正まで進めますか？",
                                operation)
    if _APPROVAL_ONLY.fullmatch(current):
        return dict(status="inspect_only", dispatch=False, reason="approval_is_not_a_new_edit",
                    next_action="record_approval_for_the_exact_candidate_without_editing")
    if target is None and (_UNRESOLVED.fullmatch(current) or
                           (_TARGET_POINTER.search(current) and _REVISION.search(current))):
        return _question_result("unresolved_target",
                                "修正するのはどの画像、カット、またはコマですか？",
                                operation)
    if operation in ("rig", "movement") and target is None and _REVISION.search(current):
        return _question_result("unresolved_rig_or_motion",
                                "修正するリグや動作の版と、対象の関節・区間を指定できますか？",
                                operation)
    if (_HAND_VISIBILITY.search(current) and _VISIBILITY.search(current)
            and _REVISION.search(current) and not _VISIBLE_ORDER.search(current)):
        return _question_result("ambiguous_visibility",
                                "今見えている指のつながりを検証しますか。それとも見える指を変える修正ですか？",
                                operation)
    dispatched = "line-art" if first_line or retained_line else operation
    return dict(status="ready", dispatch=True, operation=dispatched,
                target=target, task=task,
                review_required=first_line or retained_line or operation == "line-art")
