"""运行配置：端口、跨域、运行环境。"""
from __future__ import annotations

from dataclasses import dataclass, field
import os


@dataclass(frozen=True)
class Settings:
    app_name: str = "考古发掘资料管理系统"
    env: str = "local"
    port: int = 8000
    allowed_origins: list[str] = field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ]
    )
    page_size_default: int = 20
    page_size_max: int = 200
    # 项目容差：控制点残差超过该值即判为不合格，相关地块不得放样。
    project_tolerance_cm: float = field(
        default_factory=lambda: float(os.environ.get("PROJECT_TOLERANCE_CM", "5"))
    )


settings = Settings()
