"""实验只选择运行模式，模型 API 设置统一从 env 读取。"""

from pathlib import Path
from infra.api import ApiSettings
from localizer import Localizer
from options import RuntimeOptions
from repository.runtime import RepositoryRuntime


def create_localizer(repository: RepositoryRuntime, options: RuntimeOptions,
                     output: Path, env_path: Path | None = None) -> Localizer:
    settings = None
    if (options.scorer_mode == "discriminative" or options.feedback_mode != "off"
            or options.skeleton_selection):
        path = env_path if env_path is not None else Path(__file__).resolve().parents[2] / ".env"
        settings = ApiSettings.from_env(path)
    return Localizer(repository, options, trace_directory=output / "traces", api_settings=settings)
