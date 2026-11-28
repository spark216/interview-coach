"""Opt-in development policy for choosing a project quote and follow-up scope."""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .follow_up import _candidate_quotes, _fixed, _resolve


POLICY = "personal-evidence-v2"
_PERSONAL_CLAUSE = re.compile(
    r"(?:^|[，,；;：:])\s*(?:(?:后来|然后|接着|具体|其中|最后|这部分|主要)\s*)?"
    r"(?:由我(?:本人)?|我(?:本人)?|本人)(?!们|方|司)([^，,；;：:]+)"
)
_ACTION = re.compile(r"实现|编写|撰写|写了|修复|重写|重构|加入|加了|新增|增加|改成|改为|切换|迁移|拆分|拆成|合并|替换|搭建|接入|设计|补了|录制|测试|复现|验证|核对|测量|回放|调整|设置|标注|比较")
_UNCERTAIN = re.compile(r"计划|打算|想|准备|考虑|可能|应该|听说|没有|未|没|只是|协助|参与")
_GENERIC_OBJECT = re.compile(r"(?:一些|一部分|这部分|一个功能|功能|项目|性能|系统|效果|体验|相关功能|相关内容|相关工作|几个接口)(?:了|等)?$")
_CHECK = re.compile(r"(?:用|通过|拿)[^，,；;。]{2,48}(?:验证|核对|检查|复现|对照|回放|比较|测量|测试)|(?:跑了|核对了|做过|测过|验证了|回放了|比较了)[^，,；;。]{3,48}")
_CHECK_DONE = re.compile(r"验证|核对|检查|复现|对照|回放|比较|测量|测试|评测|用例|结果")


def _personal_action(quote: str) -> bool:
    for clause in _PERSONAL_CLAUSE.findall(quote):
        action = _ACTION.search(clause)
        if action is None or _UNCERTAIN.search(clause[:action.start()]):
            continue
        detail = clause[action.end():].strip().lstrip("了着过")
        if len(detail) >= 3 and not _GENERIC_OBJECT.fullmatch(detail):
            return True
    return False


def _has_completed_check(quote: str) -> bool:
    for match in _CHECK.finditer(quote):
        clause_start = max(quote.rfind(mark, 0, match.start()) for mark in "，,；;") + 1
        if _CHECK_DONE.search(match[0]) and not _UNCERTAIN.search(quote[clause_start:match.end()]):
            return True
    return False


class PersonalEvidenceFollowUp:
    def __init__(self, upstream: Callable[[dict[str, Any]], dict[str, str]]):
        self.upstream = upstream

    def __call__(self, attempt: dict[str, Any]) -> dict[str, str]:
        quote = next((candidate for candidate in _candidate_quotes(attempt["manual_transcript"])
                      if _personal_action(candidate)), None)
        if quote is None:
            result = _resolve(attempt, {"decision": "clarify"}, "guard")
            return {**result, "policy": POLICY, "focus": "clarify"}

        # Keep the existing transport timeout and response validation.
        result = self.upstream({"id": attempt["id"], "manual_transcript": quote})
        if result["mode"] != "anchored":
            return {**result, "policy": POLICY, "focus": result["mode"]}
        if result.get("quote") != quote:
            return {**_fixed(attempt, "model", "invalid_evidence"), "policy": POLICY, "focus": "fixed"}
        if _has_completed_check(quote):
            return {
                **result, "policy": POLICY, "focus": "coverage_gap",
                "prompt": "你提到的验证还缺哪种边界情况？你会怎样补测？",
                "hint": "说明尚未覆盖的输入或失败情形，以及怎样判定补测结果。",
            }
        return {**result, "policy": POLICY, "focus": "verification"}
