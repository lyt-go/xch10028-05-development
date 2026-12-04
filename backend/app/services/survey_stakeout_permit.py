"""放样范围凭单 -- 测绘组发掘前签发，按区段列明可用/暂停范围，供探方开始发掘接续。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.survey_scope import (
    VOID_STATUS,
    as_list,
    permit_usage,
    resolve_extent,
)
from app.store import store

ACTIVE_STATUSES = ["已签发"]


class SurveyStakeoutPermitService(BaseModuleService):
    MODULE = "survey_stakeout_permit"
    ENTITY = "放样范围凭单"
    LIST_FIELDS = ["凭单编号", "探方编号", "所属遗址", "测绘记录", "覆盖区段",
                   "已用区段", "签发人", "签发日期", "备注说明"]
    REQUIRED_FIELDS = ["凭单编号", "探方编号", "所属遗址", "测绘记录", "覆盖区段"]
    STATUS_ORDER = ["待签发", "已签发", "已领用", "已用完", "已复查", "已作废"]
    ACTION_RULES = {
        "签发凭单": "已签发",
        "领用凭单": "已领用",
        "作废凭单": "已作废",
        "测绘复查": "已复查",
    }
    NEGATIVE_ACTIONS = ["作废凭单"]
    LINK_FIELD = "所属遗址"
    LINK_TARGET = "site_register"
    LINK_TARGET_FIELD = "遗址编号"
    CROSS_CHECK = [
        {"actions": ["签发凭单"], "module": "site_register",
         "link_field": "所属遗址", "target_field": "遗址编号",
         "require_statuses": ["已入库", "发掘中"], "require_exists": True},
    ]

    def _create_entry(self, values: dict[str, Any]):
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        entry["覆盖区段"] = as_list(entry.get("覆盖区段"))
        entry["已用区段"] = []
        return entry, missing

    # ---- 凭单查询 -------------------------------------------------

    def find_permit(self, reference: Any, trench_code: str = "") -> dict[str, Any] | None:
        """按凭单编号或 id 查回凭单；作废凭单仍可查回，由调用方按状态拒绝使用。

        已落桩后续测量要按原凭单查回，所以这里不能把「已作废/已用完」凭单藏起来。
        """
        text = str(reference or "").strip()
        if not text:
            return None
        for permit in store.rows(self.MODULE):
            candidates = {
                str(permit.get("id", "")),
                str(permit.get("凭单编号", "")),
            }
            if text not in candidates:
                continue
            if trench_code and str(permit.get("探方编号", "")) != trench_code:
                continue
            return permit
        return None

    def permits_for_trench(self, trench_code: str) -> list[dict[str, Any]]:
        return [
            permit for permit in store.rows(self.MODULE)
            if str(permit.get("探方编号", "")) == str(trench_code)
            and str(permit.get("status", "")) != VOID_STATUS
        ]

    def current_permit(self, trench_code: str) -> dict[str, Any] | None:
        """取该探方最近一张仍可继续的凭单（优先已领用，含部分区段待复测的凭单）。"""
        permits = [
            permit for permit in self.permits_for_trench(trench_code)
            if str(permit.get("status", "")) in ("已领用", "已签发", "已复查", "已用完")
        ]
        for permit in permits:
            if str(permit.get("status", "")) == "已领用":
                return permit
        usable = [
            permit for permit in permits
            if self.usage(permit)["can_continue"] or permit.get("status") != "已用完"
        ]
        return (usable or permits or [None])[-1]

    def usage(self, permit: dict[str, Any]) -> dict[str, Any]:
        return permit_usage(permit, store.rows("survey_control_point"))

    def permitted_usage(self, reference: Any, trench_code: str = "") -> dict[str, Any]:
        permit = self.find_permit(reference, trench_code)
        if permit is None:
            return {"ok": False, "message": f"凭单 {reference} 不存在"}
        if str(permit.get("status", "")) == VOID_STATUS:
            return {"ok": False, "message": f"凭单 {permit.get('凭单编号')} 已作废，不能使用"}
        usage = self.usage(permit)
        usage["ok"] = True
        return usage

    # ---- 领用/复查 -------------------------------------------------

    def claim(
        self,
        entry_id: int,
        *,
        extents: list[str] | None = None,
        operator: str = "技师",
        mode: str = "按整张范围领用",
    ) -> dict[str, Any]:
        """技师领取放样许可。签发后、现场使用前执行一次。

        领取时把覆盖区段固化为凭单范围；已用区段留空，由后续「开始发掘」追加。
        """
        with store.edit(self.MODULE):
            permit = store.find(self.MODULE, entry_id)
            if permit is None:
                return {"ok": False, "message": f"凭单 {entry_id} 不存在"}
            if str(permit.get("status", "")) == VOID_STATUS:
                return {"ok": False, "message": "凭单已作废，不能领用"}
            if str(permit.get("status", "")) in ("已签发", "已复查"):
                permit["status"] = "已领用"
            elif str(permit.get("status", "")) == "已用完" and as_list(permit.get("领取范围")):
                # 已领用过的凭单再次核对可用范围时，不重置已用区段。
                permit["status"] = "已领用"
            elif str(permit.get("status", "")) != "已领用":
                return {"ok": False, "message": "凭单尚未签发或已用完，不能领用"}
            permit["pending"] = True
            permit["领用人"] = operator
            permit["领用时间"] = permit.get("领用时间") or _now()
            permit["领用方式"] = mode

            covered = as_list(permit.get("覆盖区段"))
            if extents:
                selected = [
                    resolved for resolved in (
                        resolve_extent(item, covered, str(permit.get("探方编号", "")))
                        for item in extents
                    ) if resolved
                ]
                if not selected:
                    return {"ok": False, "message": "领用区段都不在凭单覆盖范围内"}
                permit["领取范围"] = selected
            elif permit.get("领取范围") and permit.get("领用时间"):
                # 重复核对待用范围时保留原领取范围，不擅自扩到整张凭单。
                permit["领取范围"] = as_list(permit.get("领取范围"))
            else:
                permit["领取范围"] = covered

            claimed = permit["领取范围"]
            usage = self.usage(permit)
            message = f"凭单 {permit.get('凭单编号')} 已领用，范围 {'、'.join(claimed)}"
            if usage["verdict"] == "whole_wait":
                message += "；当前无合格测点支撑，整张范围等待测绘组复查"
            elif usage["awaiting_recheck_extents"]:
                message += (
                    f"；其中 {'、'.join(usage['continue_extents'])} 段可继续，"
                    f"{'、'.join(usage['awaiting_recheck_extents'])} 段暂停待复查"
                )
            return {
                "ok": True,
                "message": message,
                "permit": permit,
                "usage": usage,
            }

    def recheck(self, entry_id: int, *, extents: list[str] | None = None) -> dict[str, Any]:
        """测绘组复查凭单：重新按当前控制点口径判定范围。"""
        with store.edit(self.MODULE):
            permit = store.find(self.MODULE, entry_id)
            if permit is None:
                return {"ok": False, "message": f"凭单 {entry_id} 不存在"}
            permit["复查时间"] = _now()
            if extents:
                covered = as_list(permit.get("覆盖区段"))
                selected = [
                    resolved for resolved in (
                        resolve_extent(item, covered, str(permit.get("探方编号", "")))
                        for item in extents
                    ) if resolved
                ]
                permit["复查区段"] = selected or covered
            permit["status"] = "已复查"
            usage = self.usage(permit)
            return {
                "ok": True,
                "message": f"凭单 {permit.get('凭单编号')} 已复查：{usage['verdict_text']}",
                "permit": permit,
                "usage": usage,
            }

    def consume_extents(
        self,
        permit: dict[str, Any],
        extents: list[str],
        *,
        trench_code: str = "",
    ) -> list[str]:
        """把区段登记为已用；重复登记同一区段时返回实际新增的区段。

        已用区段只追加不重写，因此并发或重复调用不会把同一区段记成两次，
        也不会影响凭单上其他仍在进行中的区段。
        """
        covered = as_list(permit.get("覆盖区段"))
        used = as_list(permit.get("已用区段"))
        added: list[str] = []
        for item in extents:
            resolved = resolve_extent(item, covered, trench_code)
            if resolved and resolved not in used:
                used.append(resolved)
                added.append(resolved)
        permit["已用区段"] = used
        if len(used) >= len([extent for extent in covered if extent]):
            permit["status"] = "已用完"
        return added


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")
