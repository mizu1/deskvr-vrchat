# 桌面模拟器内播放 ARDY 动作

使用 `run.py` 或 `start.bat` 启动桌面模拟器。真实运行时默认绑定 `127.0.0.1:7879`，供本机 Surfcore 提交 ARDY 的 SOMA77 NPZ。生成模型仍在 ARDY 推理服务中运行。只有收到动作时，桌面模拟器才会导入 NumPy。

- `GET /health` 返回 `vdvr-desktop-motion/1`。
- `POST /play` 接受 `application/octet-stream`，一次播放一段。完成过渡后返回 `frames` 和 `seconds`。忙碌时返回 409。

`run.py` 保持为 GlassVR 和 VRChat OSC 的姿态发送端。ARDY 动作驱动头显位置、手部和当前配置中的身体追踪点，开始和结束都和桌面姿态过渡。GlassVR 头显和 OSC 头部参考使用同一个位置，鼠标仍控制视角朝向，键盘输入照常。动作使用 `config.json` 中已有的身高和追踪配置。

在 VRChat 的 `Settings → Tracking & IK` 中开启 `Allow FullBody Tracking FBT` 并关闭 `FBT Locomotion Animation`，这样游戏内的走跑动画就不会覆盖腿部追踪。打开 `Calibrate FBT` 后按 `F7`，桌面模拟器会结束正在播放的动作并给出校准姿态。

启动这个模式时，保持桌面模拟器运行。独立的 `vdvr.ardy` 和 `vdvr.live` 播放器会直接发送姿态，适用于单独运行的场景。

本机验证可运行 `python -B -m unittest tests.test_desktop_motion`。测试使用临时端口和模拟姿态循环。
