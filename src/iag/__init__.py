"""OGAS 群星多 Agent 平台。

顶层包只公开稳定的平台版本。领域逻辑、执行桥和具体 Application 必须通过
各自子包访问，避免重新形成旧版运行目录中的隐式耦合。
"""

# The single release version (PEP 440).  Derived from it: pyproject metadata, the platform
# API version, the diplomacy mod descriptor; apps/desktop/package.json carries the same
# version in npm form and a desktop test keeps the two equal (`iag.version.semver`).
__version__ = "0.6.1.00"
