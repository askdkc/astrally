"""Conservative preflight of a director's wording before creative dispatch.

This is not a natural-language interpreter or an approval authority. It spots
bounded high-risk speech acts and fails closed on the ambiguities it recognizes.
Only the exact supplied words may become the production task.
"""

from __future__ import annotations

import re
import unicodedata

from astrally.core.rules import decide

OPERATIONS = (
    "auto", "diagnose", "line-art", "color", "animation", "movement", "rig", "replace",
    "production",
)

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
_POLITE_EDIT = re.compile(
    r"^(?:can|could|would|will) you (?:fix|revise|redo|create|draw|show|render)\b"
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
    r"^(?:(?:looks )?(?:good|ok(?:ay)?|yes)|いいね|これで[\s]*(?:ok|よい|いい)"
    r"|承認|はい)[。.!！\s]*$"
)
_VISIBLE_ORDER = re.compile(
    r"(?:\b(?:show|expose|display|make)\b.{0,60}\b(?:fingers?|digits?|fingertips?)\b)"
    r"|(?:指|本).{0,30}(?:見せて|見えるように|出して|出せ|露出させ)"
)
_FOLLOW_INSTRUCTION = re.compile(
    r"(?:^|\b)(?:and then|then|instead)\b|その後|それから|次に|ついでに"
)
_MIXED_SCOPE = re.compile(r"彩色|動画に反映|差し替|\b(?:colou?r|animate|replace)\b")
_MAX_TASK = 32000

_INSPECTIONS = {
    2: ("question_is_not_an_edit", "answer_from_evidence_without_editing"),
    4: ("explicit_read_only", "answer_from_evidence_without_editing"),
    9: ("approval_is_not_a_new_edit", "record_approval_for_the_exact_candidate_without_editing"),
}
_CLARIFICATIONS = {
    3: (
        "question_mixed_with_edit",
        "先に原因を説明しますか。それとも、説明とは別にこの対象の修正まで進めますか？",
    ),
    5: (
        "line_art_approval_pending",
        "対象の線画は承認済みですか？ 承認した版と、次に許可する工程を教えてもらえますか？",
    ),
    6: (
        "conflicting_review_scope",
        "まず線画だけを確認しますか。それとも、確認後に別の工程を依頼しますか？",
    ),
    7: (
        "line_art_approval_pending",
        "線画の確認だけを続けますか。それとも、承認した版の次工程を指定しますか？",
    ),
    8: (
        "reported_defect_has_no_edit",
        "この不具合の原因確認だけですか。それとも、対象を指定して修正まで進めますか？",
    ),
    10: ("unresolved_target", "修正するのはどの画像、カット、またはコマですか？"),
    11: (
        "unresolved_rig_or_motion", "修正するリグや動作の版と、対象の関節・区間を指定できますか？",
    ),
    12: (
        "ambiguous_visibility",
        "今見えている指のつながりを検証しますか。それとも見える指を変える修正ですか？",
    ),
}


def _normalize(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_TASK:
        raise ValueError(f"{label} must be non-empty and at most {_MAX_TASK} characters")
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _line_art_gate(text: str) -> bool:
    return bool(_LINE_ART.search(text) and _REVIEW_FIRST.search(text) and
                not _LINE_NOT_NEEDED.search(text))


def assess(task: str, *, operation: str = "auto", target: str | None = None,
           prior_task: str | None = None) -> dict:
    """Recognize lexical facts and let Lispect select the dispatch disposition."""
    if operation not in OPERATIONS:
        raise ValueError("Unknown production operation")
    if target is not None and (not isinstance(target, str) or not target.strip() or len(target) > 200):
        raise ValueError("target must identify a cut, frame, or saved candidate (max 200 characters)")
    current = _normalize(task, "task")
    previous = _normalize(prior_task, "prior_task") if prior_task is not None else ""
    revision = bool(_REVISION.search(current))
    starts_edit = bool(_ACTION_AT_START.match(current))
    question = decide(
        "diagnosis", bool(_QUESTION_WORD.search(current)),
        bool(_QUESTION_DELIMITER.search(current)), starts_edit,
        bool(_POLITE_EDIT.match(current)), revision, bool(_EXPLANATION.search(current)),
    )
    action = decide(
        "director_action", OPERATIONS.index(operation), target is not None,
        question, revision, bool(_FOLLOW_INSTRUCTION.search(current)),
        _line_art_gate(current),
        _line_art_gate(previous), bool(_LINE_ART.search(current)),
        bool(_MIXED_SCOPE.search(current)), bool(_DEFECT_REPORT.search(current)),
        starts_edit, bool(_APPROVAL_ONLY.fullmatch(current)), bool(_UNRESOLVED.fullmatch(current)),
        bool(_TARGET_POINTER.search(current)),
        bool(_HAND_VISIBILITY.search(current) and _VISIBILITY.search(current)
             and not _VISIBLE_ORDER.search(current)),
    )
    if action in _INSPECTIONS:
        reason, next_action = _INSPECTIONS[action]
        return dict(
            status="inspect_only", dispatch=False, reason=reason, next_action=next_action,
        )
    if action in _CLARIFICATIONS:
        reason, clarification = _CLARIFICATIONS[action]
        return dict(status="clarification_required", dispatch=False, reason=reason,
                    question=clarification, requested_operation=operation)
    if action not in (0, 1):
        raise ValueError("Invalid Lispect director action")
    dispatched = "line-art" if action == 1 else operation
    return dict(status="ready", dispatch=True, operation=dispatched, target=target, task=task,
                review_required=dispatched == "line-art")
