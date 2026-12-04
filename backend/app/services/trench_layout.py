"""探方布设 -- 遗址内发掘探方的规划与管理。上游依赖遗址登记。"""
from __future__ import annotations
from typing import Any
from app.services.base import BaseModuleService
from app.services.survey_scope import as_list
from app.store import store


class TrenchLayoutService(BaseModuleService):
    MODULE = "trench_layout"
    ENTITY = "探方档案"
    LIST_FIELDS = ["探方编号", "所属遗址", "边长尺寸", "探方坐标", "发掘层位",
                   "布设人", "布设日期", "备注说明", "放样凭单", "开始发掘区段", "作业状态"]
    REQUIRED_FIELDS = ["探方编号", "所属遗址", "边长尺寸"]
    STATUS_ORDER = ["待布设", "已布设", "发掘中", "已发掘"]
    ACTION_RULES = {"确认探方": "已布设", "开始发掘": "发掘中", "完成发掘": "已发掘"}
    NEGATIVE_ACTIONS = []
    LINK_FIELD = "所属遗址"
    LINK_TARGET = "site_register"
    LINK_TARGET_FIELD = "遗址编号"
    CROSS_CHECK = [
        {"actions": ["确认探方", "开始发掘"], "module": "site_register",
         "link_field": "所属遗址", "target_field": "遗址编号",
         "require_statuses": ["已入库", "发掘中"], "require_exists": True},
    ]

    def run_action_details(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        """「开始发掘」必须接续一张已领用的放样范围凭单。

        探方和凭单放在同一个写事务里更新：开始发掘与末端残差更正并发时，
        要么先拿到更正后的判定结果，要么整体失败并原样返回可继续的范围。
        """
        if action != "开始发掘":
            return super().run_action_details(entry_id, action, context)

        context = context or {}
        from app.services import service_for

        permit_service = service_for("survey_stakeout_permit")
        with store.edit_many(self.MODULE, "survey_stakeout_permit"):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档", None
            trench_code = str(entry.get("探方编号", ""))

            if permit_service is None:
                return None, "放样凭单服务未注册，无法开始发掘", None

            reference = context.get("permit") or entry.get("放样凭单")
            permit = (
                permit_service.find_permit(reference, trench_code)
                if reference
                else permit_service.current_permit(trench_code)
            )
            if permit is None:
                return None, (
                    "开始发掘必须关联已领用的放样范围凭单；"
                    f"探方 {trench_code} 当前没有可用凭单"
                ), None
            if str(permit.get("status", "")) == "已作废":
                return None, f"凭单 {permit.get('凭单编号')} 已作废，不能开始发掘", None
            if str(permit.get("status", "")) not in ("已领用", "已复查", "已用完"):
                return None, (
                    f"凭单 {permit.get('凭单编号')} 尚未由技师领用，不能开始发掘"
                ), None

            usage = permit_service.usage(permit)
            usable = usage["usable_extents"]
            suspended = usage["awaiting_recheck_extents"]
            covered = as_list(permit.get("覆盖区段"))
            used = as_list(permit.get("已用区段"))
            remaining = [extent for extent in covered if extent not in used]

            # 已领用的凭单在仍有区段可用时保持「已领用」，不因为一段暂停就整张作废。
            if str(permit.get("status", "")) == "已用完" and usable:
                permit["status"] = "已领用"

            requested = context.get("extents") or context.get("context", {}).get("extents")
            # 用户显式指定区段时，续用已放样且仍可核证的区段属于重复核对，不算消耗。
            if requested and not remaining:
                resolved_known = []
                for item in requested:
                    match = next(
                        (extent for extent in usage["already_staked_extents"]
                         if str(item) == extent or str(item).casefold() == extent.casefold()),
                        None,
                    )
                    if match is None:
                        return None, (
                            f"区段 {item} 当前没有独立合格测点支撑，不能开始发掘"
                        ), self._details(entry, permit, usage)
                    if match not in resolved_known:
                        resolved_known.append(match)
                requested_extents = resolved_known
                added = []
                reused_note = ""
            elif not remaining:
                # 已全部放样：允许重复核对，但绝不重复计入已用区段。
                requested_extents = []
                added = []
                reused_note = "；凭单覆盖区段此前已全部放样，本次不重复登记已用区段"
            elif requested:
                resolved = []
                for item in requested:
                    match = next(
                        (extent for extent in usage["continue_extents"]
                         if str(item) == extent or str(item).casefold() == extent.casefold()),
                        None,
                    )
                    if match is None:
                        return None, (
                            f"区段 {item} 当前没有独立合格测点支撑，不能开始发掘"
                        ), self._details(entry, permit, usage)
                    if match not in resolved:
                        resolved.append(match)
                requested_extents = resolved
                reused_note = ""
            elif not usable:
                return None, (
                    f"当前无可开始区段：{usage['verdict_text']}；"
                    "探方未开始发掘，待复测控制点已送回测绘队"
                ), self._details(entry, permit, usage)
            else:
                requested_extents = list(usable)
                reused_note = ""

            if remaining:
                added = permit_service.consume_extents(
                    permit, requested_extents, trench_code=trench_code
                )
                if len(as_list(permit.get("已用区段"))) < len(covered):
                    # 还有区段待复测，凭单保持已领用，留待后续续用。
                    permit["status"] = "已领用"
            if action == "开始发掘" and entry.get("status") == "已布设":
                entry["status"] = "发掘中"
                entry["pending"] = True
            entry["abnormal"] = False
            started = list(entry.get("开始发掘区段") or as_list(entry.get("开始发掘区段")))
            for extent in requested_extents:
                if extent not in started:
                    started.append(extent)
            entry["开始发掘区段"] = started
            entry["作业状态"] = (
                "部分区段暂停" if suspended else "整张范围可用"
            )

            if requested_extents:
                message = (
                    f"探方 {trench_code} 已按凭单 {permit.get('凭单编号')} 开始发掘，"
                    f"可独立核证区段：{'、'.join(requested_extents)}"
                )
            else:
                message = (
                    f"探方 {trench_code} 凭单 {permit.get('凭单编号')} 覆盖区段均已放样，"
                    "本次不新增区段"
                )
            if suspended:
                message += (
                    f"；{('、'.join(suspended))} 段测点待复测、暂停开挖"
                )
            if usage["pending_control_points"]:
                message += "；待复测控制点已送回测绘队"
            message += reused_note

            details = self._details(entry, permit, usage)
            details["started_extents"] = requested_extents
            details["newly_used_extents"] = added
            details["suspended_extents"] = suspended
            details["continuing_scope"] = usage["continuing_scope"]
            return entry, message, details

    @staticmethod
    def _details(entry: dict[str, Any], permit: dict[str, Any], usage: dict[str, Any]) -> dict[str, Any]:
        return {
            "trench": entry.get("探方编号"),
            "permit": permit.get("凭单编号"),
            "permit_status": permit.get("status"),
            "verdict": usage["verdict"],
            "verdict_text": usage["verdict_text"],
            "usable_extents": usage["usable_extents"],
            "suspended_extents": usage["suspended_extents"],
            "used_extents": usage["used_extents"],
            "started_extents": entry.get("开始发掘区段"),
            "work_state": entry.get("作业状态"),
            "verified_scope": usage["verified_scope"],
            "pending_control_points": usage["pending_control_points"],
            "tolerance_cm": usage["tolerance_cm"],
            "extent_assessments": usage["remaining_assessments"],
        }

    def stakeout_status(self, trench_id: int, permit_ref: Any = None) -> dict[str, Any]:
        """核对探方当前能否继续：只在有独立合格测点支撑的区段继续，还是整张等待复查。"""
        entry = store.find(self.MODULE, trench_id)
        if entry is None:
            return {"ok": False, "message": f"探方 {trench_id} 不存在"}
        trench_code = str(entry.get("探方编号", ""))
        from app.services import service_for

        permit_service = service_for("survey_stakeout_permit")
        if permit_service is None:
            return {"ok": False, "message": "放样凭单服务未注册"}
        reference = permit_ref or entry.get("放样凭单")
        permit = (
            permit_service.find_permit(reference, trench_code)
            if reference
            else permit_service.current_permit(trench_code)
        )
        if permit is None:
            return {"ok": False, "message": f"探方 {trench_code} 没有可用放样凭单"}
        if str(permit.get("status", "")) == "已作废":
            return {"ok": False, "message": f"凭单 {permit.get('凭单编号')} 已作废"}

        usage = permit_service.usage(permit)
        stake_summary: dict[str, Any] | None = None
        stake_service = service_for("survey_stake")
        if stake_service is not None:
            stake_summary = stake_service.stakes_for_permit(
                permit.get("凭单编号", ""), trench_code
            )
        started = as_list(entry.get("开始发掘区段"))
        return {
            "ok": True,
            "trench": trench_code,
            "trench_status": entry.get("status"),
            "permit": permit.get("凭单编号"),
            "permit_status": permit.get("status"),
            "verdict": usage["verdict"],
            "verdict_text": usage["verdict_text"],
            "can_continue": usage["can_continue"],
            "continue_extents": usage["continue_extents"],
            "already_staked_extents": usage["already_staked_extents"],
            "already_started_extents": started,
            "suspended_extents": usage["suspended_extents"],
            "wait_for_recheck": usage["wait_for_recheck"],
            "extents_awaiting_recheck": usage["extents_awaiting_recheck"],
            "awaiting_recheck_extents": usage["awaiting_recheck_extents"],
            "whole_permit_wait": usage["verdict"] in ("whole_wait", "used_wait_recheck"),
            "partial_continue": usage["verdict"] in ("partial_continue",),
            "verified_scope": usage["verified_scope"],
            "continuing_scope": usage["continuing_scope"],
            "continuing_scope": usage["continuing_scope"],
            "pending_control_points": usage["pending_control_points"],
            "extent_assessments": usage["remaining_assessments"],
            "used_extent_assessments": usage["used_assessments"],
            "existing_stakes": stake_summary["stakes"] if stake_summary else [],
            "existing_stake_count": stake_summary["count"] if stake_summary else 0,
            "tolerance_cm": usage["tolerance_cm"],
        }

    def trench_strata_overview(self, trench_id: int) -> dict[str, Any]:
        """探方地层概览：该探方下的所有地层、遗物、遗迹。"""
        entry = store.find(self.MODULE, trench_id)
        if entry is None:
            return {"ok": False, "message": f"探方 {trench_id} 不存在"}
        trench_code = entry.get("探方编号", "")
        strata = [r for r in store.rows("stratum_record")
                  if str(r.get("所属探方", "")) == trench_code]
        features = [r for r in store.rows("feature_record")
                    if str(r.get("所属探方", "")) == trench_code]
        all_artifacts = []
        for s in strata:
            all_artifacts.extend([r for r in store.rows("artifact_register")
                                  if str(r.get("出土层位", "")) == s.get("层位编号", "")])
        journals = [r for r in store.rows("daily_journal")
                    if str(r.get("所属探方", "")) == trench_code]
        samples = [r for r in store.rows("soil_sample_tag")
                   if any(str(r.get("取样层位", "")) == s.get("层位编号", "") for s in strata)]
        photos = [r for r in store.rows("photography_log")
                  if any(str(r.get("拍摄对象", "")) == f.get("遗迹编号", "") for f in features)]
        drawings = [r for r in store.rows("drawing_archive")
                    if any(str(r.get("绘图对象", "")) == f.get("遗迹编号", "") for f in features)]
        return {
            "ok": True, "trench": entry,
            "strata": len(strata), "features": len(features),
            "artifacts": len(all_artifacts), "journals": len(journals),
            "samples": len(samples), "photos": len(photos), "drawings": len(drawings),
            "strata_list": [{"id": s["id"], "code": s.get("层位编号"), "depth": s.get("层厚数据"), "status": s.get("status")} for s in strata],
        }

    def generate_trench_grid(self, site_code: str = "") -> dict[str, Any]:
        """生成探方布局网格图数据。"""
        trenches = store.rows(self.MODULE)
        if site_code:
            trenches = [r for r in trenches if str(r.get("所属遗址", "")) == site_code]
        grid_cells = []
        for t in trenches:
            coord = t.get("探方坐标", "")
            size = t.get("边长尺寸", "")
            strata_count = sum(1 for r in store.rows("stratum_record")
                               if str(r.get("所属探方", "")) == t.get("探方编号", ""))
            grid_cells.append({
                "id": t["id"], "code": t.get("探方编号", ""),
                "coord": coord, "size": size,
                "status": t.get("status", ""),
                "strata_count": strata_count,
            })
        return {"ok": True, "grid": grid_cells, "count": len(grid_cells)}