"""考古发掘资料管理系统 后端服务入口。

启动：uvicorn app.main:app --host 127.0.0.1 --port 8000
健康检查：GET /api/health
跨模块查询：GET /api/cross-ref/{module}/{id}, GET /api/link-chain/{module}/{id}, GET /api/module-stats/{module}
"""
from __future__ import annotations
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routers import ROUTERS
from app.schemas import ActionResult
from app.services import service_for
from app.store import store

app = FastAPI(title="考古发掘资料管理系统", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict[str, object]:
    return {"ok": True, "app": settings.app_name, "modules": len(store.module_names())}


@app.get("/api/overview")
def overview() -> dict[str, object]:
    return store.overview()


# --- 跨模块数据链路 API ---


@app.get("/api/cross-ref/{module}/{entry_id}")
def cross_ref(
    module: str, entry_id: int, direction: str = "downstream"
) -> dict[str, Any]:
    """查询指定记录的上游/下游关联记录。direction=upstream|downstream"""
    svc = service_for(module)
    if svc is None:
        raise HTTPException(status_code=404, detail=f"未知模块：{module}")
    result = svc.cross_ref(entry_id, direction)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("message", "查询失败"))
    return result


@app.get("/api/link-chain/{module}/{entry_id}")
def link_chain(module: str, entry_id: int) -> dict[str, Any]:
    """构建从当前记录出发的完整数据链路。"""
    svc = service_for(module)
    if svc is None:
        raise HTTPException(status_code=404, detail=f"未知模块：{module}")
    result = svc.link_chain(entry_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("message", "链路构建失败"))
    return result


@app.get("/api/module-stats/{module}")
def module_stats(module: str) -> dict[str, Any]:
    """返回模块统计摘要（含跨模块引用计数）。"""
    svc = service_for(module)
    if svc is None:
        raise HTTPException(status_code=404, detail=f"未知模块：{module}")
    return svc.module_stats()


# --- 领域专用跨模块查询 ---


@app.get("/api/trench-grid")
def trench_grid(site_code: str = "") -> dict[str, Any]:
    """探方布局网格数据（供前端可视化）。"""
    svc = service_for("trench_layout")
    if svc is None:
        raise HTTPException(status_code=500, detail="探方服务未注册")
    return svc.generate_trench_grid(site_code)


@app.get("/api/stratum-profile")
def stratum_profile(trench_code: str = "") -> dict[str, Any]:
    """地层柱状图数据（供前端可视化）。"""
    svc = service_for("stratum_record")
    if svc is None:
        raise HTTPException(status_code=500, detail="地层服务未注册")
    return svc.stratum_profile(trench_code)


@app.get("/api/restoration-progress")
def restoration_progress() -> dict[str, Any]:
    """文物修复全局进度（供前端进度条可视化）。"""
    svc = service_for("restoration_record")
    if svc is None:
        raise HTTPException(status_code=500, detail="修复服务未注册")
    return svc.restoration_progress()


@app.get("/api/site-overview/{site_id}")
def site_complete_overview(site_id: int) -> dict[str, Any]:
    svc = service_for("site_register")
    if svc is None:
        raise HTTPException(status_code=500, detail="遗址服务未注册")
    return svc.site_complete_overview(site_id)


@app.get("/api/trench-overview/{trench_id}")
def trench_strata_overview(trench_id: int) -> dict[str, Any]:
    svc = service_for("trench_layout")
    if svc is None:
        raise HTTPException(status_code=500, detail="探方服务未注册")
    return svc.trench_strata_overview(trench_id)


# --- 放样范围判定：控制点残差、凭单与已落桩 ---


@app.get("/api/survey-scope")
def survey_scope(
    site: str = "", survey: str = "", extent: str = "", trench: str = ""
) -> dict[str, Any]:
    """按区段返回合格测点范围、待复测控制点与不合格原因（可独立核证）。"""
    svc = service_for("survey_control_point")
    if svc is None:
        raise HTTPException(status_code=500, detail="控制点服务未注册")
    extents = [item for item in extent.split(",") if item.strip()] if extent else None
    return svc.scope_assessment(
        site=site, survey=survey, extents=extents, trench_code=trench)


@app.post("/api/survey-control-points/{point_id}/residual", response_model=ActionResult)
def correct_control_point_residual(point_id: int, payload: dict[str, Any]) -> ActionResult:
    """测绘组补报/更正控制点残差；受影响凭单会给出当前可怎么用。"""
    svc = service_for("survey_control_point")
    if svc is None:
        raise HTTPException(status_code=500, detail="控制点服务未注册")
    residual = payload.get("residual", payload.get("残差厘米"))
    result = svc.update_residual(
        point_id, residual, reviewer=payload.get("reviewer"),
        keep_verified=bool(payload.get("keep_verified", False)),
    )
    return ActionResult(
        ok=bool(result.get("ok")), message=result.get("message", ""),
        entry=result.get("point"), details=result,
    )


@app.post("/api/survey-control-points", response_model=ActionResult)
def attach_control_point(payload: dict[str, Any]) -> ActionResult:
    """接入补测点；同名但归属其他遗址的控制点一律拒绝。"""
    svc = service_for("survey_control_point")
    if svc is None:
        raise HTTPException(status_code=500, detail="控制点服务未注册")
    values = payload.get("values", payload)
    result = svc.attach_point(values)
    return ActionResult(
        ok=bool(result.get("ok")), message=result.get("message", ""),
        entry=result.get("point"), details=result,
    )


@app.get("/api/stakeout-permits")
def list_stakeout_permits(
    trench: str = "", site: str = "", survey: str = ""
) -> dict[str, Any]:
    """列出放样凭单及其当前可怎么用（未作废）。"""
    svc = service_for("survey_stakeout_permit")
    if svc is None:
        raise HTTPException(status_code=500, detail="凭单服务未注册")
    items = []
    for permit in store.rows("survey_stakeout_permit"):
        if permit.get("status") == "已作废":
            continue
        if trench and str(permit.get("探方编号", "")) != trench:
            continue
        if site and str(permit.get("所属遗址", "")) != site:
            continue
        if survey and str(permit.get("测绘记录", "")) != survey:
            continue
        usage = svc.usage(permit)
        items.append({
            "id": permit.get("id"),
            "凭单编号": permit.get("凭单编号"),
            "探方编号": permit.get("探方编号"),
            "status": permit.get("status"),
            "覆盖区段": usage["covered_extents"],
            "已用区段": usage["used_extents"],
            "verdict": usage["verdict"],
            "verdict_text": usage["verdict_text"],
            "continue_extents": usage["continue_extents"],
            "awaiting_recheck_extents": usage["awaiting_recheck_extents"],
            "can_continue": usage["can_continue"],
        })
    return {"ok": True, "items": items, "total": len(items)}


@app.get("/api/survey-control-points")
def list_control_points(
    site: str = "", survey: str = "", extent: str = ""
) -> dict[str, Any]:
    """列出控制点及每个点的容差判定结果。"""
    svc = service_for("survey_control_point")
    if svc is None:
        raise HTTPException(status_code=500, detail="控制点服务未注册")
    items = []
    for point in store.rows("survey_control_point"):
        if site and str(point.get("所属遗址", "")) != site:
            continue
        if survey and str(point.get("测绘记录", "")) != survey:
            continue
        if extent and extent not in [str(e) for e in (point.get("放样区段") or [])]:
            continue
        items.append({**point, "assessment": svc.assess(point)})
    return {"ok": True, "items": items, "total": len(items)}


@app.post("/api/trench-stakeout-status", response_model=ActionResult)
def trench_stakeout_status_post(payload: dict[str, Any]) -> ActionResult:
    """提示某探方当前能否只在有独立合格测点支撑的区段继续。"""
    svc = service_for("trench_layout")
    if svc is None:
        raise HTTPException(status_code=500, detail="探方服务未注册")
    trench_id = payload.get("trench_id") or payload.get("id")
    if trench_id is None:
        return ActionResult(ok=False, message="需要提供 trench_id")
    result = svc.stakeout_status(int(trench_id), payload.get("permit") or None)
    return ActionResult(
        ok=bool(result.get("ok")), message=result.get("verdict_text", result.get("message", "")),
        details=result)


@app.get("/api/stakeout-usage")
def stakeout_usage(
    permit: str = "", trench: str = "", permit_ref: str = ""
) -> dict[str, Any]:
    """凭单当前还能怎么用：剩余可用区段、暂停区段与待复测控制点。"""
    svc = service_for("survey_stakeout_permit")
    if svc is None:
        raise HTTPException(status_code=500, detail="凭单服务未注册")
    reference = permit or permit_ref
    if not reference and trench:
        current = svc.current_permit(trench)
        if current is None:
            raise HTTPException(status_code=404, detail=f"探方 {trench} 没有可用凭单")
        reference = str(current.get("凭单编号", ""))
    result = svc.permitted_usage(reference, trench)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("message", "查询失败"))
    return result


@app.post("/api/stakeout-usage", response_model=ActionResult)
def stakeout_usage_post(payload: dict[str, Any]) -> ActionResult:
    """按凭单核对当前可怎么用（POST 形式，便于前端带完整核证信息）。"""
    svc = service_for("survey_stakeout_permit")
    if svc is None:
        raise HTTPException(status_code=500, detail="凭单服务未注册")
    reference = payload.get("permit") or payload.get("permit_ref")
    if not reference and payload.get("trench"):
        current = svc.current_permit(str(payload["trench"]))
        if current is None:
            return ActionResult(ok=False, message=f"探方 {payload['trench']} 没有可用凭单")
        reference = current.get("凭单编号", "")
    result = svc.permitted_usage(reference, payload.get("trench", ""))
    if not result.get("ok"):
        return ActionResult(ok=False, message=result.get("message", "查询失败"))
    return ActionResult(
        ok=True, message=result.get("verdict_text", ""), entry=result.get("permit_entry"),
        details=result)


@app.post("/api/stakeout-permits/{permit_id}/claim", response_model=ActionResult)
def claim_stakeout_permit(permit_id: int, payload: dict[str, Any]) -> ActionResult:
    """技师领取放样许可（签发后、现场使用前一次）。"""
    svc = service_for("survey_stakeout_permit")
    if svc is None:
        raise HTTPException(status_code=500, detail="凭单服务未注册")
    result = svc.claim(
        permit_id, extents=payload.get("extents"),
        operator=payload.get("operator") or "技师",
    )
    return ActionResult(
        ok=bool(result.get("ok")), message=result.get("message", ""),
        entry=result.get("permit"), details=result,
    )


@app.post("/api/stakeout-permits/{permit_id}/recheck", response_model=ActionResult)
def recheck_stakeout_permit(permit_id: int, payload: dict[str, Any]) -> ActionResult:
    """测绘组复查凭单，按当前残差口径重新判定范围。"""
    svc = service_for("survey_stakeout_permit")
    if svc is None:
        raise HTTPException(status_code=500, detail="凭单服务未注册")
    result = svc.recheck(permit_id, extents=payload.get("extents"))
    return ActionResult(
        ok=bool(result.get("ok")), message=result.get("message", ""),
        entry=result.get("permit"), details=result,
    )


@app.get("/api/trench-stakeout-status/{trench_id}")
def trench_stakeout_status(trench_id: int, permit: str = "") -> dict[str, Any]:
    """核对探方当前能否只在有独立合格测点支撑的那一段继续，还是整张凭单等待复查。"""
    svc = service_for("trench_layout")
    if svc is None:
        raise HTTPException(status_code=500, detail="探方服务未注册")
    result = svc.stakeout_status(trench_id, permit or None)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("message", "查询失败"))
    return result


@app.get("/api/survey-stakes")
def survey_stakes(
    permit: str = "", trench: str = "", permit_ref: str = ""
) -> dict[str, Any]:
    """按原凭单查回已落桩，保留落桩来源与落桩时间。"""
    svc = service_for("survey_stake")
    if svc is None:
        raise HTTPException(status_code=500, detail="放样桩服务未注册")
    return svc.stakes_for_permit(permit or permit_ref, trench)


@app.post("/api/survey-stakes", response_model=ActionResult)
def register_survey_stake(payload: dict[str, Any]) -> ActionResult:
    """登记落桩；已落桩的重复测量只能登记为「测量复核」。"""
    svc = service_for("survey_stake")
    if svc is None:
        raise HTTPException(status_code=500, detail="放样桩服务未注册")
    values = payload.get("values", payload)
    result = svc.register_stake(values)
    return ActionResult(
        ok=bool(result.get("ok")), message=result.get("message", ""),
        entry=result.get("stake"), details=result,
    )


@app.get("/api/artifact-lifecycle/{artifact_id}")
def artifact_lifecycle(artifact_id: int) -> dict[str, Any]:
    svc = service_for("artifact_register")
    if svc is None:
        raise HTTPException(status_code=500, detail="遗物服务未注册")
    return svc.artifact_lifecycle(artifact_id)


@app.get("/api/feature-media/{feature_id}")
def feature_media_overview(feature_id: int) -> dict[str, Any]:
    svc = service_for("feature_record")
    if svc is None:
        raise HTTPException(status_code=500, detail="遗迹服务未注册")
    return svc.feature_media_overview(feature_id)


@app.get("/api/sample-dating/{sample_id}")
def sample_dating_pipeline(sample_id: int) -> dict[str, Any]:
    svc = service_for("soil_sample_tag")
    if svc is None:
        raise HTTPException(status_code=500, detail="土样服务未注册")
    return svc.sample_dating_pipeline(sample_id)


@app.get("/api/survey-binding/{survey_id}")
def survey_coordinate_binding(survey_id: int) -> dict[str, Any]:
    svc = service_for("survey_mapping")
    if svc is None:
        raise HTTPException(status_code=500, detail="测绘服务未注册")
    return svc.survey_coordinate_binding(survey_id)


@app.get("/api/journal-export")
def journal_report_export(trench_code: str = "") -> dict[str, Any]:
    svc = service_for("daily_journal")
    if svc is None:
        raise HTTPException(status_code=500, detail="日志服务未注册")
    return svc.journal_report_export(trench_code)


@app.get("/api/report-aggregation/{report_id}")
def report_aggregation(report_id: int) -> dict[str, Any]:
    svc = service_for("field_report")
    if svc is None:
        raise HTTPException(status_code=500, detail="报告服务未注册")
    return svc.report_aggregation(report_id)


@app.get("/api/env-alerts")
def env_alert_summary() -> dict[str, Any]:
    svc = service_for("conservation_env")
    if svc is None:
        raise HTTPException(status_code=500, detail="环境服务未注册")
    return svc.env_alert_summary()


@app.get("/api/paper-materials/{paper_id}")
def paper_research_materials(paper_id: int) -> dict[str, Any]:
    svc = service_for("academic_paper")
    if svc is None:
        raise HTTPException(status_code=500, detail="论文服务未注册")
    return svc.paper_research_materials(paper_id)


@app.get("/api/team-contribution/{team_id}")
def team_contribution_map(team_id: int) -> dict[str, Any]:
    svc = service_for("cooperation_team")
    if svc is None:
        raise HTTPException(status_code=500, detail="团队服务未注册")
    return svc.team_contribution_map(team_id)


@app.get("/api/outreach-sources/{outreach_id}")
def outreach_material_sources(outreach_id: int) -> dict[str, Any]:
    svc = service_for("public_outreach")
    if svc is None:
        raise HTTPException(status_code=500, detail="传播服务未注册")
    return svc.outreach_material_sources(outreach_id)


@app.get("/api/ceramic-matrix")
def typology_matrix() -> dict[str, Any]:
    svc = service_for("ceramic_typology")
    if svc is None:
        raise HTTPException(status_code=500, detail="陶器服务未注册")
    return svc.typology_matrix()


@app.get("/api/dating-summary")
def dating_summary() -> dict[str, Any]:
    svc = service_for("dating_test")
    if svc is None:
        raise HTTPException(status_code=500, detail="测年服务未注册")
    return svc.dating_summary()


# 资源路由含 /api/{module}，必须放在固定路径之后注册，
# 否则固定路径会被动态路径抢先匹配。
for module in ROUTERS:
    app.include_router(module.router)
