# AEFlow 核心架构设计 (Architecture Blueprint)

> Status: active | Authority: mixed (Part I user-approved; Part II ai-derived)

## Part I: User Design

*Persistent owner intent (`Authority: user-approved`). Never silently override, dilute, or bypass.*

### 1. 设计初衷与视口隔离边界

现有的多模态计算机控制智能体（Computer-Use Agent）普遍直接基于操作系统的主屏幕进行全屏截屏与绝对坐标注入。这种方式在以下场景中遇到严重阻碍：
- **多显示器环境**：坐标系跨越主副屏时出现负坐标或缩放失真；
- **后台窗口遮挡**：模型关注的目标窗口容易被弹窗、侧边栏或无关窗口遮挡；
- **操作漂移**：缺少类似会议投屏的“选择分享屏幕/窗口”能力，导致 Agent 的注意力被全局无关信息分散。

**AgentEverywhereFlow (AEFlow)** 将会议软件的“投屏共享（Screen-Cast Sharing）”理念引入具身智能体领域：
1. **视口隔离与显式坐标模式**：每一次感知与操作都严格隔离在 `TargetInfo`（目标类型、原生句柄、矩形边界）定义的局部视口 `(0, 0) -> (W, H)` 内，通过 `CoordinateProjector` 按显式 `CoordinateMode`（默认 `PIXEL`，可选 `RATIO` 与 `NORMALIZED_1000`）结合 DPI 缩放补偿完成投影，禁止透传原始全局绝对坐标。
2. **单一 `ActionBackend` 执行边界**：所有执行入口（`PythonReplEngine`、`GuardedActionEngine`、`ChatSession`、`WorkflowRunner`）必须通过单一 `ActionBackend`（`OSGuiBackend` 或 `CDPActionBackend`）分发动作，禁止直接绕过调用底层驱动单例或坐标投影器。

---

## Part II: AI-Derived Implementation

*Replaceable implementation layer (`Authority: ai-derived`) serving Part I.*

### 2. 总体架构分层

```mermaid
flowchart TD
    subgraph Discovery["1. 目标选择与发现 (Target Discovery)"]
        CLI["CLI / SDK / REST API"] --> Selector["TargetSelector & Capturer"]
        Selector --> Target["TargetInfo (Display / Window / Region / CDP)"]
    end

    subgraph Perception["2. 视口捕获与契约 (Viewport & Resolution Contract)"]
        Target --> CapturerRouter{"捕获后端"}
        CapturerRouter -->|OS| OSCap["Windows / Linux X11 / macOS Quartz"]
        CapturerRouter -->|Browser| CDPCap["CDP Page.captureScreenshot"]
        OSCap --> ViewportImg["Target-Relative Viewport Image (W_img x H_img)"]
        CDPCap --> ViewportImg
        ViewportImg --> VLM["Multimodal VLM (OpenAI-Compatible)"]
    end

    subgraph Execution["3. 双模式引擎与统一执行边界 (Unified ActionBackend)"]
        VLM --> DecisionRouter{"执行模式"}
        DecisionRouter -->|Minimal| REPL["PythonReplEngine (AST + Safe Builtins Sandbox)"]
        DecisionRouter -->|Guarded| GuardedEngine["GuardedActionEngine (JSON Schema + Approver)"]
        REPL --> Backend["ActionBackend (Single Execution Boundary)"]
        GuardedEngine --> Backend
        Workflow["WorkflowRunner (Zero-LLM Replay)"] --> Backend
        Backend -->|OS Target| OSBackend["OSGuiBackend -> CoordinateProjector -> OS Driver"]
        Backend -->|CDP Target| CDPBackend["CDPActionBackend -> Chrome DevTools Protocol"]
    end
```

---

## 3. 关键子系统详解

### 3.1 视口捕获与发现引擎 (`capturer/`)
- **Windows 原生 DWM / PrintWindow 机制 (`capturer/windows.py`)**：
  - 调用 `win32gui.GetWindowRect` 与 DWM 属性 `DWMWA_EXTENDED_FRAME_BOUNDS`，过滤掉系统隐形窗口（`DWMWA_CLOAKED`）与空标题句柄；
  - 默认采用 `PW_RENDERFULLCONTENT` 执行 `PrintWindow`，无需将目标窗口强制拉到顶层即可捕获独立内容，并启用 Per-Monitor DPI Aware v2。
- **Linux X11 原生 Drawable 机制 (`capturer/linux.py`)**：
  - 通过 `python-xlib` 获取目标窗口原始图像，规避 rootless XWayland / WSLg 环境下直接截取 Root Window 导致的黑屏或偏移。
- **macOS Quartz / AppKit 机制 (`capturer/macos.py`)**：
  - 基于 `CGWindowListCopyWindowInfo` 与 `CGWindowListCreateImage` 枚举并隔离捕获指定窗口。

### 3.2 统一执行边界与平台驱动 (`actions/backend.py`, `actions/drivers/`)
所有执行入口（`PythonReplEngine`、`GuardedActionEngine`、`ChatSession`、`WorkflowRunner`）都通过单一 `ActionBackend` 抽象分发动作：
- **`OSGuiBackend`**：将局部视口坐标经 `CoordinateProjector` 投影后交由平台原生驱动（`actions/drivers/win32.py`、`actions/drivers/x11.py`、`actions/drivers/macos.py`）执行。其中 Linux X11 驱动内置递归子控件命中检测（`find_x11_child_at`），可将鼠标事件直接送达 Tkinter/Qt/GTK 叶子控件。
- **`CDPActionBackend`**：通过 WebSocket 向 Chromium DevTools Protocol 直接派发 CSS 视口级鼠标、键盘与滚轮事件，实现零焦点抢占后台操作。

### 3.3 视口几何投影与显式坐标模式 (`actions/coords.py`)
`CoordinateProjector` 根据显式 `CoordinateMode`（默认 `PIXEL`，可选 `RATIO` `[0.0, 1.0]` 与 `NORMALIZED_1000` `[0, 1000]`）和 DPI/Retina 截图比例完成局部到全局坐标变换：

1. **解析局部坐标 `(x_px, y_px)`**：
   - `PIXEL`：直接使用传入像素坐标，彻底消除 `(1, 1)` 被误判为归一化比例的歧义；
   - `RATIO`：按目标或截图宽高缩放（`x * W`）；
   - `NORMALIZED_1000`：按千分比缩放（`x / 1000 * W`）。
2. **DPI / Retina 缩放补偿与视口偏移投影**：
   当传入捕获图像尺寸 `(W_img, H_img)` 时，先映射至逻辑目标框 `(W_target, H_target)`：
   $$x_{\text{logical}} = x_{\text{px}} \times \frac{W_{\text{target}}}{W_{\text{img}}}, \quad y_{\text{logical}} = y_{\text{px}} \times \frac{H_{\text{target}}}{H_{\text{img}}}$$
   再叠加目标视口左上角偏移 `(X_target, Y_target)` 得到系统全局坐标：
   $$X_{\text{screen}} = X_{\text{target}} + \text{clamp}(x_{\text{logical}}, 0, W_{\text{target}} - 1), \quad Y_{\text{screen}} = Y_{\text{target}} + \text{clamp}(y_{\text{logical}}, 0, H_{\text{target}} - 1)$$
