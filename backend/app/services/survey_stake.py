"""放样桩登记 -- 记录已落桩位、所属凭单和原始落桩信息。

关键口径：按凭单查回的已落桩永远保留原凭单与原落桩标记，后续测量若再次扫到
这些点位，只能登记成「测量复核」，不会改写为「刚刚新放」。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store

STAKED_STATUS = "已落桩"


class SurveyStakeService(BaseModuleService):
    MODULE = "survey_stake"
    ENTITY = "放样桩"
    LIST_FIELDS = ["桩号", "探方编号", "所属遗址", "所属凭单", "覆盖区段",
                   "落桩人", "落桩日期", "登记来源", "备注说明"]
    REQUIRED_FIELDS = ["桩号", "探方编号", "所属凭单", "覆盖区段"]
    STATUS_ORDER = ["已落桩", "已复核", "已移交"]
    ACTION_RULES = {"复核桩位": "已复核", "移交桩位": "已移交"}
    NEGATIVE_ACTIONS = []
    LINK_FIELD = "所属遗址"
    LINK_TARGET = "site_register"
    LINK_TARGET_FIELD = "遗址编号"
    CROSS_CHECK = []

    def register_stake(self, values: dict[str, Any]) -> dict[str, Any]:
        """登记落桩。已由凭单落下的桩只允许登记「测量复核」。"""
        with store.edit(self.MODULE):
            return self._register_stake(values)

    def _register_stake(self, values: dict[str, Any]) -> dict[str, Any]:
        permit_ref = str(values.get("所属凭单", "")).strip()
        trench_code = str(values.get("探方编号", "")).strip()
        site = str(values.get("所属遗址", "")).strip()
        extent = str(values.get("覆盖区段", "")).strip()
        source = str(values.get("登记来源", "")).strip() or "现场放桩"
        if not permit_ref:
            return {"ok": False, "message": "落桩必须关联放样范围凭单"}
        if not extent:
            return {"ok": False, "message": "落桩必须写明所在区段"}

        from app.services import service_for

        permit_service = service_for("survey_stakeout_permit")
        permit = permit_service.find_permit(permit_ref, trench_code) if permit_service else None
        if permit is None:
            return {"ok": False, "message": f"凭单 {permit_ref} 不存在，不能登记落桩"}
        if str(permit.get("status", "")) == "已作废" and source != "测量复核":
            return {"ok": False, "message": f"凭单 {permit.get('凭单编号')} 已作废，不能登记新落桩"}
        if site and str(permit.get("所属遗址", "")) != site:
            return {"ok": False, "message": "落桩遗址与凭单归属不一致"}
        from app.services.survey_scope import as_list, resolve_extent

        covered = as_list(permit.get("覆盖区段"))
        resolved = resolve_extent(extent, covered, trench_code)
        if resolved is None:
            return {"ok": False, "message": f"区段 {extent} 不在凭单 {permit_ref} 的覆盖范围内"}
        if resolved not in as_list(permit.get("已用区段")):
            return {
                "ok": False,
                "message": (
                    f"区段 {resolved} 尚未通过凭单放样，"
                    "落桩需在开始发掘领取范围后登记"
                ),
            }

        existing = [
            row for row in store.rows(self.MODULE)
            if str(row.get("所属凭单", "")) in {str(permit_ref), str(permit.get("凭单编号", ""))}
            and str(row.get("桩号", "")) == str(values.get("桩号", ""))
        ]
        if existing and source != "测量复核":
            return {
                "ok": False,
                "message": (
                    f"桩 {values.get('桩号')} 已按凭单 {permit.get('凭单编号')} 落桩，"
                    "后续测量只能登记为「测量复核」，不能登记成刚刚新放的桩"
                ),
                "existing": existing[0],
            }

        if existing:
            # 后续测量：在原桩记录上追加「测量复核」留痕，落桩来源与落桩时间保持不变。
            stake = existing[0]
            trace = {
                "复核日期": values.get("复核日期") or values.get("落桩日期") or "",
                "复核人": values.get("落桩人") or values.get("复核人") or "测量员",
                "复核读数": values.get("备注说明", ""),
            }
            history = stake.get("测量复核记录")
            if not isinstance(history, list):
                history = []
            history.append(trace)
            stake["测量复核记录"] = history
            stake["最近复核"] = trace
            stake["status"] = "已复核"
            stake["pending"] = False
            return {
                "ok": True,
                "message": (
                    f"桩 {stake.get('桩号')} 已按原凭单 {stake.get('所属凭单')} "
                    "登记为「测量复核」，落桩来源仍为现场放桩"
                ),
                "stake": stake,
                "registered_as": "测量复核",
                "preserved_source": stake.get("登记来源"),
                "preserved_staked_at": stake.get("落桩时间"),
            }

        entry, missing = self._create_entry({
            **values,
            "所属遗址": site or permit.get("所属遗址", ""),
            "所属凭单": permit.get("凭单编号", permit_ref),
            "覆盖区段": resolved,
            "登记来源": source,
        })
        if missing:
            return {"ok": False, "message": f"缺少必填字段：{'、'.join(missing)}"}
        entry["status"] = STAKED_STATUS
        entry["pending"] = False
        entry["落桩时间"] = entry.get("落桩时间") or permit.get("领用时间", "")
        return {
            "ok": True,
            "message": f"桩 {entry.get('桩号')} 已按凭单 {entry.get('所属凭单')} 登记落桩",
            "stake": entry,
        }

    def stakes_for_permit(self, permit_ref: Any, trench_code: str = "") -> dict[str, Any]:
        """按原凭单查回已落桩；不改写任何落桩来源或落桩时间。"""
        from app.services import service_for

        permit_service = service_for("survey_stakeout_permit")
        permit = permit_service.find_permit(permit_ref, trench_code) if permit_service else None
        permit_code = str(permit_ref)
        if permit is not None:
            permit_code = str(permit.get("凭单编号", permit_ref))
        stakes = [
            row for row in store.rows(self.MODULE)
            if str(row.get("所属凭单", "")) in {permit_code, str(permit_ref)}
            and (not trench_code or str(row.get("探方编号", "")) == trench_code)
        ]
        return {
            "ok": True,
            "permit": permit_code,
            "permit_entry": permit,
            "stakes": stakes,
            "count": len(stakes),
            "note": "已落桩按原凭单保留落桩来源与落桩时间",
        }
