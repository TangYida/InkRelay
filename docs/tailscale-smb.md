# 两台电脑，先选谁来存文件

Mac 始终负责运行 Codex。两种接法的区别是文件放在哪里。两边各解压一份程序，把程序留在本机，单独建一个收件箱共享。

| 情况 | Mac 做什么 | Windows 做什么 |
| --- | --- | --- |
| A　文件放在 Mac | 双击 `Start.command`，第一次把收件箱共享出来 | 双击 `Connect.cmd`，连接 Mac |
| B　文件放在 Windows | 双击 `Mount.command`，连接 Windows | 首次共享空目录，此后打开 `chat.html` |

只选一行。A 适合大多数情况，Windows 合上盖子后，Mac 还能继续处理收到的任务。B 适合资料需要留在 Windows 上的情况，两台电脑都要在线。

## 先确认网络

在同一局域网里，记下开共享的那台电脑的局域网 IPv4 地址。Mac 在「系统设置 → 网络 → 当前连接 → 详细信息 → TCP/IP」里找，Windows 在「设置 → 网络和 Internet → 当前连接 → 属性」里找。

如果人不在同一处，两端[安装并登录 Tailscale](https://tailscale.com/docs/how-to/quickstart)。自己的设备可以加入同一私网；和朋友协作时，可以由存文件的一方[分享这台设备](https://tailscale.com/docs/features/sharing)。在 Tailscale 设备列表里复制共享端的地址。下面用的 IP 是示例。

只允许协作设备通过 SMB 访问共享端。请核对[私网访问规则](https://tailscale.com/docs/features/access-control/grants/grants-explained)和共享端的防火墙，不要把 [TCP 445](https://learn.microsoft.com/zh-cn/windows-server/storage/file-server/smb-secure-traffic) 转发到公网。Chat 的本机页面只供处理端自己使用，不用把网页地址发给对方。

## A　Mac 共享，Windows 连接

### 第一次在 Mac 上设置

1. 在 Mac 双击 `Start.command`。在访达按 ⇧⌘H，找到刚创建的 `InkRelay-Inbox`。若已有旧版收件箱，按原路径启动，例如 `./Start.command "$HOME/Inbox"`，下文也换成实际共享名。
2. 在「系统设置 → 用户与群组」为协作者创建[仅限共享的账户](https://support.apple.com/zh-cn/guide/mac-help/mtusr001/mac)。无需把自己的 Mac 登录密码交给朋友。
3. 进入「系统设置 → 通用 → 共享」，打开「文件共享」，点旁边的详情按钮。将收件箱加入共享文件夹，给刚才的账户读写权限。不要把个人目录、代码目录或私有状态目录一起共享。
4. 在「选项」里[启用 SMB 文件共享](https://support.apple.com/zh-cn/guide/mac-help/mh14107/mac)，允许该账户从 Windows 连接。依据系统提示确认。检查现有文件和新建文件都可以由两边读写。
5. 告诉对方 Mac 的地址、共享名和专用账户短名称。通过可信渠道提供专用账户密码。

### 在 Windows 上打开

双击 `Connect.cmd`，输入 Mac 的 IP。如果共享名是默认值 `InkRelay-Inbox`，只填 IP 就行。也可以在解压目录打开普通 PowerShell，运行一条命令。

```powershell
.\Connect.cmd 100.80.12.34
```

先输入共享账户名，再在 Windows 提示时输入密码。输入密码时不显示字符，输完按回车。脚本会复用已有映射，或者选一个可用盘符并打开 Chat。点「选择文件夹」，选脚本提示的位置，允许读写。授权可让网页读取对话、列出材料，并在发送时更新 `prompt.md`。

- 自定义共享名可以写成 `\\100.80.12.34\读书会`。若共享目录下还有一层收件箱，也可以写 `\\100.80.12.34\InkRelay\Inbox`。选择这个子目录即可。
- 如果浏览器不让选盘符根目录，可以在 Mac 上把收件箱设在一个专用空目录的下一层，例如以 `./Start.command "$HOME/InkRelay-Share/Inbox"` 新建收件箱，仅共享专用的 `InkRelay-Share`，Windows 填 `\\100.80.12.34\InkRelay-Share\Inbox`。不要直接移动有历史记录的目录。
- 已经用[资源管理器映射共享目录](https://support.microsoft.com/zh-cn/windows/experience/connectivity-networking/file-sharing-over-a-network-in-windows)时，也可以直接用 Edge 或 Chrome 打开 [Chat](../chat.html) 选择文件夹。

## B　Windows 共享，Mac 连接

1. **Windows** 新建一个空的 `Inbox`。右键「显示更多选项 → 授予访问权限 → 特定人员」，给专用账户读写权限。保留密码保护，核对[共享权限](https://support.microsoft.com/zh-cn/windows/experience/connectivity-networking/file-sharing-over-a-network-in-windows)和「安全」选项卡里的文件权限。把 Windows 地址、共享名和专用账户信息提供给 Mac 使用者。
2. **Mac** 双击 `Mount.command`，粘贴类似 `smb://100.80.12.56/Inbox` 的共享地址。也可以在项目目录运行下面这一条命令。只填到共享根目录，密码留在[访达登录框](https://support.apple.com/zh-cn/guide/mac-help/mchlp1660/mac)中填写。
3. **Windows** 等 `Inbox` 里出现 `prompt.md`，再放入材料。直接用 Edge 或 Chrome 打开 [Chat](../chat.html)，选本地的 `Inbox`。不需要再映射网络盘。

```sh
./Mount.command 'smb://100.80.12.56/Inbox'
```

Mac 会等访达完成连接，最多等 90 秒。连接上后，它按服务器、共享名和文件系统核对实际卷，再启动 Chat。若此前已经连接，就复用挂载。启动窗口关闭后，访达里的共享卷仍会保留。

## 先试一条

在 Chat 发 `ls`。如果能看到目录列表或空目录提示，就说明消息和回复都能传过去。接着放一个很短的文本文件，点「引用文件」，请 Codex 复述第一行，确认内容一致。最后再试一次保存文稿。

| 现象 | 怎么处理 |
| --- | --- |
| 找不到网络位置 | 核对 IP、共享名、电脑是否休眠，以及两端的局域网或 Tailscale 连接 |
| Windows 报 1219 | 在资源管理器检查是否用其他账户连接了同一台服务器。先核对正在使用的网络盘，避免误断其他工作 |
| 能看文件，不能发送 | 检查文件和目录的读写权限。浏览器可能要在同一目录创建临时文件，再替换原文件 |
| 只有等待接收 | 两边打开同一个 `prompt.md` 核对最后一条消息。检查 Mac 启动窗口是否还在运行 |
| Mac 显示找不到本机记录、目录不空或卷标记错误 | 检查卷名是否多了 `-1`，退出多余的挂载，恢复原来的路径和系统用户。不要删掉目录标记和历史对话 |

## 用完后

启动窗口按 Ctrl+C。Windows 从「此电脑」右键相应网络盘，选择「断开连接」；Mac 在访达弹出对应卷。结束协作时，由提供文件夹的一方撤销共享账户权限，并取消对应的 Tailscale 分享。已经复制到另一台电脑上的文件仍由对方保管。
