# 让处理端在登录后自动运行

先用 `./Start.command --demo` 完成一次问答，确认 `~/InkRelay-Demo` 已创建。以下示例可选，默认使用 `demo`，不会调用真实模型。选择与你的系统对应的一种方式。请先停止前台监听，避免两个进程争用同一份收件箱。

如果你沿用 Windows 提供共享、Mac 挂载的接法，请把示例目录替换成初始化时的挂载点，在参数内另加 `--require-mount`。后台进程不会替你登录 SMB、唤醒电脑或重新挂载磁盘。登录后还要确认这台电脑有权读取该卷。

## macOS · launchd

1. 记下项目目录、个人主目录和 Python 3.9+ 解释器的绝对路径，分别对应 `pwd`、`echo "$HOME"` 和 `command -v python3` 的输出。建议把代码放在用户自己的常用程序目录，避开系统限制后台进程读取的位置。
2. 复制 [local.inkrelay.watch.plist](../examples/local.inkrelay.watch.plist) 到 `~/Library/LaunchAgents/`，用文本编辑器将其中的 `PROJECT_DIR`、`HOME_DIR` 与 `PYTHON_BIN` 替换为上一步查到的绝对路径。保留路径里的空格。不要使用 `~` 或 `$HOME` 代替绝对路径。若路径中有 `&`，在 XML 中请写为 `&amp;`。
3. 确认已退出前台演示。在终端检查配置并加载。

```sh
file="$HOME/Library/LaunchAgents/local.inkrelay.watch.plist"
plutil -lint "$file" && launchctl bootstrap "gui/$(id -u)" "$file"
launchctl print "gui/$(id -u)/local.inkrelay.watch"
```

在另一端追加一条请求检查回复。若失败，查看 `~/Library/Logs/inkrelay-error.log`。切换模型前先卸载服务，再修改后端参数并重复加载命令。

```sh
launchctl bootout "gui/$(id -u)/local.inkrelay.watch"
```

长期停用时，将这个 plist 移出 LaunchAgents 目录。配置启用了异常退出重启，若路径填错，要先停用再修复。

## Linux · systemd 用户服务

以下示例假定项目放在 `~/InkRelay`，Python 在 `/usr/bin/python3`，收件箱为 `~/InkRelay-Demo`。若不同，请先修改 [inkrelay.service](../examples/inkrelay.service) 中的路径。`%h` 表示当前用户主目录。

```sh
mkdir -p "$HOME/.config/systemd/user"
cp examples/inkrelay.service "$HOME/.config/systemd/user/inkrelay.service"
systemctl --user daemon-reload
systemctl --user enable --now inkrelay.service
systemctl --user status inkrelay.service
```

用 `journalctl --user -u inkrelay.service -n 30` 查看最近的运行信息。修改配置后执行 `systemctl --user daemon-reload` 和 `systemctl --user restart inkrelay.service`。停用时执行 `systemctl --user disable --now inkrelay.service`。

## 切换为真实模型

先在前台用 `Start.command` 创建正式收件箱，停止前台进程，再把模板里的 `InkRelay-Demo` 改成 `InkRelay-Inbox` 或已初始化的正式路径。后台服务一般不读取交互式终端的环境变量。可将示例中的 `demo` 改成 `openai`，并在服务环境中为本地模型设置 `INKRELAY_BASE_URL` 和 `INKRELAY_MODEL`。若走 Codex 模式，改成 `codex`，并按需设置 `INKRELAY_CODEX_BIN` 为可执行文件绝对路径。先用相同的系统账户完成主机登录。不要把 API 密钥提交到示例文件。

进一步排查可在本机查看 `man launchd.plist`、`man launchctl` 或 `man systemd.service`。
