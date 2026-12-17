# Applications

`apps/` 保存可直接启动或打包的进程入口，不放领域核心逻辑。

- `platform_backend/`：OGAS 后端，桌面端启动并通过回环 HTTP 访问它。
- `desktop/`：Electron 桌面端（舰桥界面、悬浮窗、打包配置）。
