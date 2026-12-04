"""放样范围判定：控制点残差、项目容差与凭单覆盖区段的共享判定。

判定口径（各模块共用，避免路由层和单个服务各自解释）：
- 只有同时满足「同一遗址 + 同一测绘记录 + 已复核 + 残差不超过项目容差」的控制点，
  才能支撑对应区段放样；
- 同名但归属其他遗址的控制点，不能补到本次测线的缺口；
- 一个区段至少要有一个合格测点，才算「可独立核证」的地块；
- 凭单里被判为不可核证的剩余区段一律暂停，不合格测点送回测绘队复测。
"""
from __future__ import annotations

import json
import re
from typing import Any

from app.config import settings

VOID_STATUS = "已作废"
VERIFIED_STATUS = "已核"


def as_list(value: Any) -> list[str]:
    """把「覆盖区段」这类多值字段统一成列表。

    兼容列表、JSON 字符串、中文/英文逗号、分号、顿号分隔的字符串。
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        items = [str(item) for item in value]
    else:
        text = str(value).strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                decoded = json.loads(text)
            except (ValueError, TypeError):
                decoded = None
            if isinstance(decoded, list):
                items = [str(item) for item in decoded]
            else:
                items = re.split(r"[，,;；、\n]+", text)
        else:
            items = re.split(r"[，,;；、\n]+", text)
    return [item.strip() for item in items if item.strip()]


def to_cm(value: Any) -> float | None:
    """把残差读数解析成厘米数值；无法解析时返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"[-+]?\d+(?:\.\d+)?", str(value or ""))
    return float(match.group()) if match else None


def residual_of(point: dict[str, Any]) -> float | None:
    return to_cm(point.get("残差厘米"))


def tolerance_cm() -> float:
    return float(settings.project_tolerance_cm)


def _summary(point: dict[str, Any]) -> dict[str, Any]:
    residual = residual_of(point)
    return {
        "id": point.get("id"),
        "控制点编号": point.get("控制点编号"),
        "点名": point.get("点名"),
        "所属遗址": point.get("所属遗址"),
        "测绘记录": point.get("测绘记录"),
        "放样区段": point.get("放样区段"),
        "残差厘米": residual if residual is not None else point.get("残差厘米"),
        "status": point.get("status"),
    }


def approval_blocker(point: dict[str, Any], tolerance: float | None = None) -> str:
    """复核通过（待复核 -> 已核）的拦截理由；只核残差与归属，不看当前复核状态。"""
    tolerance = tolerance_cm() if tolerance is None else tolerance
    if str(point.get("status", "")) == VOID_STATUS:
        return "控制点已作废"
    if not str(point.get("所属遗址", "")).strip():
        return "缺少所属遗址"
    if not str(point.get("测绘记录", "")).strip():
        return "缺少测绘记录"
    residual = residual_of(point)
    if residual is None:
        return "残差读数缺失，需测绘队复测"
    if abs(residual) > tolerance:
        return f"残差 {residual:g} 厘米超出项目容差 {tolerance:g} 厘米，待测绘队复测"
    return ""


def classify_point(
    point: dict[str, Any],
    site: str,
    survey: str,
    tolerance: float | None = None,
) -> tuple[str, str]:
    """把控制点归为 qualified / pending / excluded，并给出可读原因。"""
    tolerance = tolerance_cm() if tolerance is None else tolerance
    if str(point.get("status", "")) == VOID_STATUS:
        return "excluded", "控制点已作废"
    point_site = str(point.get("所属遗址", "")).strip()
    if site and point_site != site:
        # 关键口径：同名控制点不能跨遗址借调。
        return "excluded", "同名控制点归属其他遗址，不能补到本次测线"
    point_survey = str(point.get("测绘记录", "")).strip()
    if survey and point_survey != survey:
        return "excluded", "控制点不属于本凭单的测绘记录，不能补到本次测线"
    residual = residual_of(point)
    if residual is None:
        return "pending", "残差读数缺失，需测绘队复测"
    if abs(residual) > tolerance:
        return "pending", (
            f"残差 {residual:g} 厘米超出项目容差 {tolerance:g} 厘米，待测绘队复测"
        )
    if str(point.get("status", "")) != VERIFIED_STATUS:
        return "pending", "控制点尚未复核，待测绘队复测"
    if point.get("abnormal"):
        return "pending", "控制点被标记异常，待测绘队复测"
    return "qualified", ""


def assess_extents(
    control_rows: list[dict[str, Any]],
    extents: list[str],
    site: str,
    survey: str,
    tolerance: float | None = None,
) -> list[dict[str, Any]]:
    """逐区段判定是否有合格控制点支撑。"""
    tolerance = tolerance_cm() if tolerance is None else tolerance
    assessments: list[dict[str, Any]] = []
    for extent in extents:
        matched = [
            point for point in control_rows
            if extent in as_list(point.get("放样区段"))
        ]
        qualified: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        excluded: list[dict[str, Any]] = []
        for point in matched:
            state, reason = classify_point(point, site, survey, tolerance)
            summary = _summary(point)
            if state == "qualified":
                qualified.append(summary)
            elif state == "pending":
                summary["reason"] = reason
                pending.append(summary)
            else:
                summary["reason"] = reason
                excluded.append(summary)
        assessments.append({
            "extent": extent,
            "supported": bool(qualified),
            "independent_support": bool(qualified),
            "qualified_points": qualified,
            "pending_points": pending,
            "excluded_points": excluded,
            "tolerance_cm": tolerance,
        })
    return assessments


def verified_scope(assessments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """返回可独立核证的区段及其测点，供接口回执直接说明测量范围。"""
    scope: list[dict[str, Any]] = []
    for item in assessments:
        for point in item["qualified_points"]:
            scope.append({
                "extent": item["extent"],
                "控制点编号": point["控制点编号"],
                "点名": point["点名"],
                "残差厘米": point["残差厘米"],
                "tolerance_cm": item["tolerance_cm"],
            })
    return scope


def pending_control_points(assessments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """汇总需要送回测绘队复测的控制点（同一编号只返回一次）。"""
    seen: set[tuple[str, str]] = set()
    pending: list[dict[str, Any]] = []
    for item in assessments:
        for point in item["pending_points"]:
            key = (str(point["控制点编号"]), str(point["放样区段"]))
            if key in seen:
                continue
            seen.add(key)
            pending.append({
                "控制点编号": point["控制点编号"],
                "点名": point["点名"],
                "放样区段": point["放样区段"],
                "残差厘米": point["残差厘米"],
                "reason": point.get("reason", ""),
                "action": "送回测绘队复测",
            })
    return pending


def permit_usage(
    permit: dict[str, Any],
    control_rows: list[dict[str, Any]],
    tolerance: float | None = None,
) -> dict[str, Any]:
    """计算凭单当前还能怎么用：剩余区段、可用区段、暂停区段与判定结论。"""
    tolerance = tolerance_cm() if tolerance is None else tolerance
    covered = as_list(permit.get("覆盖区段"))
    used = as_list(permit.get("已用区段"))
    remaining = [extent for extent in covered if extent not in used]
    site = str(permit.get("所属遗址", "")).strip()
    survey = str(permit.get("测绘记录", "")).strip()

    remaining_assessments = assess_extents(control_rows, remaining, site, survey, tolerance)
    used_assessments = assess_extents(control_rows, used, site, survey, tolerance)
    usable = [item["extent"] for item in remaining_assessments if item["supported"]]
    suspended = [item["extent"] for item in remaining_assessments if not item["supported"]]

    # 已放样段里仍保持独立核证的段，可以继续作业，不必随暂停段一起停。
    used_ok = [item["extent"] for item in used_assessments if item["supported"]]
    used_bad = [item["extent"] for item in used_assessments if not item["supported"]]
    continued = [extent for extent in used if extent not in used_bad]
    awaiting = suspended + used_bad
    can_continue = bool(usable or continued)

    if not remaining and not used_bad:
        verdict = "used_up"
        verdict_text = "凭单覆盖区段已全部使用"
    elif not remaining:
        # 覆盖区段全部放样后，已用区段仍可能因控制点更正而失去支撑。
        verdict = "used_wait_recheck"
        verdict_text = (
            f"已用区段 {('、'.join(used_bad))} 的控制点残差需复核；"
            "凭单覆盖区段已全部放样，请在已核区段继续并送测绘组复查"
            if used_ok else
            f"已用区段 {('、'.join(used_bad))} 的控制点残差需复核；"
            "整张凭单等待测绘组复查"
        )
    elif not can_continue:
        verdict = "whole_wait"
        verdict_text = "剩余及已用区段均无合格测点支撑，整张凭单等待测绘组复查"
    elif awaiting:
        verdict = "partial_continue"
        verdict_text = (
            f"仅 {('、'.join(usable or continued))} 段可独立核证并继续，"
            f"{('、'.join(awaiting))} 段暂停并等待测绘组复查"
        )
    else:
        verdict = "whole_ok"
        verdict_text = "凭单剩余区段均有合格测点支撑，可按整张范围使用"

    return {
        "permit": permit.get("凭单编号"),
        "permit_id": permit.get("id"),
        "trench": permit.get("探方编号"),
        "site": site,
        "survey": survey,
        "status": permit.get("status"),
        "covered_extents": covered,
        "used_extents": used,
        "remaining_extents": remaining,
        "usable_extents": usable,
        "suspended_extents": suspended,
        "continue_extents": usable or continued,
        "already_staked_extents": used_ok,
        "awaiting_recheck_extents": awaiting,
        "can_continue": can_continue,
        "can_use_whole": bool(remaining) and not suspended,
        "wait_for_recheck": bool(awaiting),
        "extents_awaiting_recheck": awaiting,
        "verdict": verdict,
        "verdict_text": verdict_text,
        "remaining_assessments": remaining_assessments,
        "used_assessments": used_assessments,
        "verified_scope": verified_scope(
            [item for item in used_assessments + remaining_assessments if item["supported"]]
        ),
        "continuing_scope": verified_scope(
            [item for item in remaining_assessments if item["supported"]]
        ),
        "pending_control_points": pending_control_points(
            remaining_assessments + used_assessments
        ),
        "tolerance_cm": tolerance,
    }


def resolve_extent(raw: Any, covered: list[str], trench_code: str = "") -> str | None:
    """把调用方给的区段写法兑换成凭单里的区段编码。

    只在「完全相等」或「去掉探方前缀」两种写法下兑换，不做模糊包含匹配，
    避免 E-1 被错误地认成 E-10 或把别的区段借来用。
    """
    text = str(raw or "").strip()
    if not text:
        return None
    for extent in covered:
        if text == extent or text.casefold() == extent.casefold():
            return extent
        if trench_code and text in (f"{trench_code}-{extent}", f"{trench_code}:{extent}"):
            return extent
    return None
