"""AI 自然语言/概念图到外部 3D 网格获取与工程化外壳编排模块。"""

from jigcraft.ai.mesh_providers import (
    AiEnclosureResult,
    MeshGenerationRequest,
    MeshGenerationResult,
    MeshProviderName,
    fetch_ai_mesh,
    run_ai_prompt_to_enclosure,
)

__all__ = [
    "AiEnclosureResult",
    "MeshGenerationRequest",
    "MeshGenerationResult",
    "MeshProviderName",
    "fetch_ai_mesh",
    "run_ai_prompt_to_enclosure",
]
