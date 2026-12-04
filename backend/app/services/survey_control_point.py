"""放样控制点 -- 测绘组埋设并复核的测线控制点，按残差和项目容差决定放样范围。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.survey_scope import (
    approval_blocker,
    as_list,
    classify_point,
    pending_control_points,
    permit_usage,
    to_cm,
    tolerance_cm,
)
from app.store import store


class SurveyControlPointService(BaseModuleService):
    MODULE = "survey_control_point"
    ENTITY = "控制点"
    LIST_FIELDS = ["控制点编号", "点名", "所属遗址", "测绘记录", "放样区段",
                   "残差厘米", "复核人", "复核日期", "备注说明"]
    REQUIRED_FIELDS = ["控制点编号", "所属遗址", "测绘记录"]
    STATUS_ORDER = ["待复核", "已核", "已作废"]
    ACTION_RULES = {
        "复核通过": "已核",
        "退回复测": "待复核",
        "作废控制点": "已作废",
        "补报残差": "待复核",
        "更正残差": "待复核",
        "登记残差": "待复核",
        "复测结果": "已核",
    }
    NEGATIVE_ACTIONS = ["退回复测"]
    LINK_FIELD = "所属遗址"
    LINK_TARGET = "site_register"
    LINK_TARGET_FIELD = "遗址编号"
    CROSS_CHECK = []

    def run_action_details(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        """把测绘组补报残差也走通用动作接口;其余动作仍按状态流转规则执行。"""
        context = context or {}
        payload = dict(context.get("context") or {})
        residual = context.get("residual", payload.get("residual", payload.get("残差厘米")))

        if action in ("补报残差", "更正残差", "登记残差", "复测结果"):
            if residual is None:
                entry = store.find(self.MODULE, entry_id)
                return None, "补报残差需要提供 residual（残差厘米）", None
            result = self.update_residual(
                entry_id, residual,
                reviewer=context.get("reviewer") or payload.get("reviewer"),
                keep_verified=bool(context.get("keep_verified", payload.get("keep_verified", False))),
            )
            entry = store.find(self.MODULE, entry_id) if result.get("ok") else None
            return entry, result.get("message", ""), result

        if action == "复核通过" and residual is not None:
            result = self.update_residual(
                entry_id, residual,
                reviewer=context.get("reviewer") or payload.get("reviewer"),
                keep_verified=True,
            )
            entry = store.find(self.MODULE, entry_id) if result.get("ok") else None
            return entry, result.get("message", ""), result

        # 复核通过前也要先按容差判定，超容差的点不能直接转为已核。
        if action == "复核通过":
            with store.edit(self.MODULE):
                entry_now = store.find(self.MODULE, entry_id)
                if entry_now is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档", None
                reason = approval_blocker(entry_now)
                if reason:
                    entry_now["pending"] = True
                    entry_now["abnormal"] = "超" in reason
                    return None, f"控制点不能复核通过：{reason}", self.assess(entry_now)
                entry, message = self._run_action(entry_id, action)
                if entry is not None:
                    entry["pending"] = False
                    entry["abnormal"] = False
                return entry, message, None

        with store.edit(self.MODULE):
            entry, message = self._run_action(entry_id, action)
            return entry, message, None

    def assess(self, entry: dict[str, Any]) -> dict[str, Any]:
        """按项目容差判定单个控制点当前是否可用。"""
        state, reason = classify_point(
            entry,
            str(entry.get("所属遗址", "")),
            str(entry.get("测绘记录", "")),
        )
        return {
            "控制点编号": entry.get("控制点编号"),
            "state": state,
            "usable": state == "qualified",
            "reason": reason,
            "残差厘米": entry.get("残差厘米"),
            "tolerance_cm": tolerance_cm(),
            "放样区段": as_list(entry.get("放样区段")),
            "status": entry.get("status"),
            "所属遗址": entry.get("所属遗址"),
            "测绘记录": entry.get("测绘记录"),
        }

    def scope_assessment(
        self,
        *,
        site: str = "",
        survey: str = "",
        extents: list[str] | None = None,
        trench_code: str = "",
    ) -> dict[str, Any]:
        """返回一批区段的合格/待复测/排除控制点，供接口独立核证。

        extents 为空时，默认覆盖该测线下凭单登记过的区段（而不只是有点的区段），
        这样缺测点的地块会明确落在 unsupported_extents 里。
        """
        from app.services.survey_scope import assess_extents, verified_scope

        rows = [
            row for row in store.rows(self.MODULE)
            if (not site or str(row.get("所属遗址", "")) == site)
            and (not survey or str(row.get("测绘记录", "")) == survey)
        ]
        if extents is None:
            extents = sorted({
                extent
                for row in rows
                for extent in as_list(row.get("放样区段"))
            })
            for permit in store.rows("survey_stakeout_permit"):
                if site and str(permit.get("所属遗址", "")) != site:
                    continue
                if survey and str(permit.get("测绘记录", "")) != survey:
                    continue
                if trench_code and str(permit.get("探方编号", "")) != trench_code:
                    continue
                extents = sorted(set(extents) | set(as_list(permit.get("覆盖区段"))))
        assessments = assess_extents(rows, extents, site, survey)
        return {
            "ok": True,
            "site": site,
            "survey": survey,
            "tolerance_cm": tolerance_cm(),
            "extents": assessments,
            "verified_scope": verified_scope(assessments),
            "pending_control_points": pending_control_points(assessments),
            "qualified_extents": [i["extent"] for i in assessments if i["supported"]],
            "unsupported_extents": [i["extent"] for i in assessments if not i["supported"]],
        }

    def update_residual(
        self,
        entry_id: int,
        residual: Any,
        *,
        reviewer: str | None = None,
        keep_verified: bool = False,
    ) -> dict[str, Any]:
        """测绘组补报/更正残差。

        更正后控制点一律退回「待复核」并由测绘队复测；即使数值仍在容差内，
        也要重新复核过后才能重新支撑放样，避免拿旧复核结论直接开挖。
        """
        value = to_cm(residual)
        if value is None:
            return {"ok": False, "message": f"残差读数无法解析：{residual!r}"}

        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return {"ok": False, "message": f"控制点 {entry_id} 不存在"}
            old_value = entry.get("残差厘米")
            entry["残差厘米"] = value
            entry["复核人"] = reviewer or entry.get("复核人", "测绘组")
            entry["status"] = "已核" if keep_verified else "待复核"
            entry["pending"] = not keep_verified
            entry["abnormal"] = abs(value) > tolerance_cm()
            entry["备注说明"] = (
                f"残差由 {old_value} 补报更正为 {value:g} 厘米"
                + ("，维持已复核" if keep_verified else "，退回测绘队复测")
            )

            affected = self._affected_permits(entry)
            over_tolerance = abs(value) > tolerance_cm()
            message = (
                f"控制点 {entry.get('控制点编号')} 残差已更正为 {value:g} 厘米，"
                f"项目容差 {tolerance_cm():g} 厘米，"
                + ("已超出容差，" if over_tolerance else "仍在容差内，")
                + "状态退回待复核并送回测绘队复测"
            )
            return {
                "ok": True,
                "message": message,
                "point": entry,
                "assessment": self.assess(entry),
                "over_tolerance": over_tolerance,
                "affected_extents": as_list(entry.get("放样区段")),
                "affected_permits": affected,
                "dispatched_to_survey": True,
                "tolerance_cm": tolerance_cm(),
            }

    def _affected_permits(self, point: dict[str, Any]) -> list[dict[str, Any]]:
        """找出会受该控制点影响的凭单，并给出各凭单当前可怎么用。"""
        site = str(point.get("所属遗址", ""))
        survey = str(point.get("测绘记录", ""))
        extents = set(as_list(point.get("放样区段")))
        control_rows = store.rows(self.MODULE)
        affected: list[dict[str, Any]] = []
        for permit in store.rows("survey_stakeout_permit"):
            if str(permit.get("所属遗址", "")) != site:
                continue
            if str(permit.get("测绘记录", "")) != survey:
                continue
            if not extents.intersection(as_list(permit.get("覆盖区段"))):
                continue
            usage = permit_usage(permit, control_rows)
            affected.append({
                "凭单编号": permit.get("凭单编号"),
                "permit_id": permit.get("id"),
                "trench": permit.get("探方编号"),
                "verdict": usage["verdict"],
                "verdict_text": usage["verdict_text"],
                "usable_extents": usage["usable_extents"],
                "suspended_extents": usage["suspended_extents"],
                "can_continue": usage["can_continue"],
            })
        return affected

    def attach_point(self, values: dict[str, Any]) -> dict[str, Any]:
        """把补测点接入本次测线；同名但归属其他遗址的点一律拒绝。"""
        with store.edit(self.MODULE):
            return self._attach_point(values)

    def _attach_point(self, values: dict[str, Any]) -> dict[str, Any]:
        site = str(values.get("所属遗址", "")).strip()
        survey = str(values.get("测绘记录", "")).strip()
        name = str(values.get("点名") or values.get("控制点编号") or "").strip()
        if not site or not survey:
            return {"ok": False, "message": "补测点缺少所属遗址或测绘记录"}

        same_name = [
            row for row in store.rows(self.MODULE)
            if name and str(row.get("点名", "")) == name
        ]
        for row in same_name:
            if str(row.get("所属遗址", "")) != site:
                return {
                    "ok": False,
                    "message": (
                        f"控制点「{name}」归属 {row.get('所属遗址')}，"
                        f"与本次测线遗址 {site} 不一致，不能补到本次测线"
                    ),
                    "conflicts": [{
                        "控制点编号": row.get("控制点编号"),
                        "点名": row.get("点名"),
                        "所属遗址": row.get("所属遗址"),
                    }],
                }

        entry, missing = self._create_entry(values)
        if missing:
            return {"ok": False, "message": f"缺少必填字段：{'、'.join(missing)}"}
        entry["pending"] = False
        entry["abnormal"] = False
        return {
            "ok": True,
            "message": f"控制点 {entry.get('控制点编号')} 已接入测线 {survey}",
            "point": entry,
            "assessment": self.assess(entry),
        }
