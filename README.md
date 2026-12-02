# FortiReplace

**macOS 上的 FortiClient VPN 替代客户端。**

FortiReplace 使用自带的 OpenConnect 连接 Fortinet / FortiGate SSL VPN，提供菜单栏操作、多连接配置、自动重连和独立的启动选项，适合通过用户名和密码接入办公网络的场景。仓库名称为 [`sn-forti-client-replace`](https://github.com/org-sweet-night/sn-forti-client-replace)。

本项目替代的是 **FortiClient 的基础 SSL VPN 连接功能**。FortiClient 的 IPsec、企业身份集成、EMS、ZTNA 和终端防护不在当前实现范围内。本项目为独立的非官方客户端。

FortiReplace 是项目名。应用显示名称、应用标识和构建产物名称由 `app/brand.json` 在编译时确定。

## 品牌配置

`app/brand.json` 必须明确提供两个字段，仓库中的配置为：

```json
{
  "identifier": "sn",
  "brand": "SweetNight"
}
```

- `identifier` 使用小写英文字母开头，后接小写字母或数字，最多 24 个字符。它决定应用目录、Bundle ID、助手标识、用户配置目录、签名账户和维护环境变量前缀。
- `brand` 是界面品牌名称，应用显示为“品牌名称 VPN”。上述配置显示为 **SweetNight VPN**，产物为 `dist/SN VPN.app`。

构建读取这份配置，生成 Swift 常量，并将配置副本随 App 一起签名；运行中的 App 不读取仓库配置。配置文件缺失、缺少字段或字段无效时，构建失败，不使用源码默认值。修改后需要重新构建。

为已有安装升级时，保持 `identifier` 一致；不同标识对应不同的应用身份。更新源和公开验证密钥另由 `app/update-config.json` 配置。下文路径和命令使用仓库配置对应的名称。

## 目录结构

```text
app/           macOS App、XPC 助手、应用构建脚本与版本计数
service/       VPN 后台 Python 源码与 vpnc-script
helpers/       钥匙串和睡眠设置工具的 Swift 源码
scripts/       安装器、完整升级/核验入口和运行依赖准备脚本
tests/         离线测试
docs/          第三方组件说明
LICENSES/      第三方许可证原文
dist/          本地生成产物（忽略，不提交）
  SN VPN.app   当前构建的应用
  service/     安装所需的运行引擎、动态库和辅助工具
tmp/           临时检查文件（按需创建，忽略）
```

根目录只保留项目说明和仓库配置。下方命令均从仓库根目录执行；系统已安装的应用和服务路径不随源码目录调整而改变。

## 已实现的功能

| 功能 | 当前实现与边界 |
| --- | --- |
| Fortinet SSL VPN 连接 | 通过 OpenConnect 的 `--protocol=fortinet` 建立隧道，不调用 FortiClient 建立连接。 |
| 用户名和密码认证 | 首次连接时验证账号密码，后续使用保存的凭据。当前使用非交互式连接方式。 |
| 网关证书确认 | 首次连接显示证书 SHA-256 指纹，人工核对后保存公钥固定值；公钥变更或证书校验失败时停止连接。 |
| 密码安全保存 | 每条已验证配置的密码分别保存在 macOS 系统钥匙串中，不写入连接配置 JSON。 |
| 多连接配置 | 新建、编辑、删除和选择连接，配置包含名称、网关、端口、用户名；同一时间只运行一条隧道。 |
| 连接切换 | 可以切换到另一条配置；配置或认证失败时尝试恢复原配置与凭据，恢复失败会明确报错。 |
| 路由和 DNS 配置 | 通过随附的 `vpnc-script` 应用、清理网关下发的网络配置。具体分流结果取决于网关策略，没有图形化路由或 DNS 策略编辑器。 |
| 网络中断后的恢复 | OpenConnect 尝试会话重连；网络错误或会话过期退出后，后台服务按节流策略重新启动。认证、证书、额外认证或配置错误会停止自动重试。 |
| 菜单栏控制 | 菜单栏显示连接状态，支持导入配置、打开窗口、连接和断开；退出上方显示版本信息，主窗口提供重新验证入口。App 不占用 Dock。 |
| GitHub Release 更新 | 正常启动后检查签名更新源，也可在菜单中手动检查。显示发行说明并获得用户确认后才下载；通过 Sparkle 完整安装包调用事务升级器。需要首次配置发布签名公钥及公开 Release，不能跳过管理员授权或钥匙串兼容性检查。 |
| 开机启动 | 登录 macOS 时打开 App，由系统登录项管理；与自动连接分别保存和控制。 |
| 自动连接 | 打开或重新打开 App 时连接所选配置；已有连接运行时保持原连接。 |
| 日常启停免重复管理员密码 | 首次安装或更新受限助手需要管理员授权；之后由助手执行固定 VPN 操作。助手按需启动，空闲后退出。 |
| 闲置睡眠保活 | VPN 运行期间阻止系统因闲置进入睡眠，仍允许锁屏和熄屏。合盖和手动睡眠不在保活范围内，电池消耗可能增加。 |

### 连接状态如何判断

金色锁表示隧道已报告连接成功，且探测到了经 VPN 接口路由、TCP 53 端口可达的私网 DNS 地址。灰色锁表示尚未满足该条件，悬停可以查看具体状态。

这项检查只覆盖上述探测条件，不代表所有内网服务、域名解析或业务系统均已验收。没有私网 DNS、禁用 DNS TCP 端口或采用其他 DNS 架构的网络，可能出现隧道已建立但界面仍提示连接异常的情况。

## 支持范围

目前仅提供 Apple Silicon Mac 上的 Fortinet SSL VPN，使用用户名和密码登录，一次运行一条隧道。不支持 IPsec、MFA/OTP、SAML、客户端证书、EMS/ZTNA 和终端防护，也没有 Windows、Linux 或 Intel Mac 发布包。网关输入支持域名和 IPv4，完整 IPv6 尚未验收。

## 是否还需要 FortiClient

**不需要安装或运行 FortiClient。** 运行环境、连接引擎、密码存储和后台控制均由本项目提供。

首次打开且没有本项目配置时，App 提供两种方式：

- **导入现有配置**：读取本机 FortiClient 的旧版 `vpn.plist` 中可识别的 SSL VPN 连接信息，经用户确认后独立保存；不导入密码。
- **手动创建**：填写连接名称、VPN 网关、端口和用户名。不需要 FortiClient 或它的配置文件。

无法读取、没有可用的 FortiClient 配置时可以直接手动创建。已有本项目配置会保留；损坏的配置不会被自动覆盖。保存或导入只创建连接列表，首次点击连接时才确认网关证书并请求 VPN 密码。

历史配置仍保留读取旧 FortiClient 配置的兼容路径。使用旧版运行环境的用户，应先在 App 中导入或重新验证，确认独立保存后再移除旧配置。

## 开机启动与自动连接

两个选项默认关闭，含义独立：

| 开机启动 | 自动连接 | 行为 |
| --- | --- | --- |
| 关闭 | 关闭 | 登录后不自动打开；手动打开 App 后按需连接。 |
| 开启 | 关闭 | 登录后打开 App，等待手动连接。 |
| 关闭 | 开启 | 登录后不自动打开；手动打开 App 时自动连接。 |
| 开启 | 开启 | 登录后打开 App，并尝试连接所选 VPN。 |

已有连接运行时，打开 App 不会自动切换到另一条配置。手动断开不改变这两个选项，也不会因为定时刷新立即重连；下次打开或重新打开 App 时再应用自动连接选项。关闭窗口或退出 App 不会主动断开已经运行的 VPN。

自动连接只使用已验证且连接参数未更改的配置，后台静默读取系统钥匙串。读取失败时停止自动尝试并显示原因。点「重新连接」可恢复授权。若 macOS 询问是否允许凭据助手访问，选择「始终允许」后，App 会静默确认后续读取可用。

## 环境与安装

### 当前支持条件

- 当前 App 构建要求 **macOS 15.0 或以上**，支持 M1 及后续 Apple Silicon 芯片。
- 随附 OpenConnect、钥匙串工具等运行时二进制为 **Apple Silicon / arm64**。
- 下载包使用 ad-hoc 签名，没有 Developer ID 签名和 Apple 公证；首次运行可能需要在系统设置中允许。跨机器安装尚待验收。
- 运行需要可用的 `/usr/bin/python3`；部分机器需要先安装 Apple Command Line Tools 才能使用该入口。从源码构建还需要 Swift 编译工具和 macOS SDK。
- 需要可访问的 Fortinet SSL VPN 网关，以及允许用户名密码认证的账号。
- 首次安装、更新助手或更换授权本机账号需要 macOS 管理员权限。

### 下载 ZIP 安装

在 [GitHub Releases](https://github.com/org-sweet-night/sn-forti-client-replace/releases) 下载 Apple Silicon ZIP 和校验文件，解压后阅读包内 README，首次安装双击 `Install.command`；已有安装先断开 VPN、退出 App，再运行 `Update.command`，完成后执行 `bash scripts/update.sh --check`。无需 Homebrew 或自行编译；仍需 Apple Command Line Tools 提供 Python 3。详见 [下载包安装说明](docs/DISTRIBUTION.md)。

维护者从已提交源码构建发布包：

```bash
bash scripts/build-release-runtime.sh
bash scripts/prepare-runtime.sh
bash app/build.sh
python3 -m unittest discover -s tests
python3 scripts/release.py --package
```

下载包的连接引擎和 TLS 动态库来自固定版本的上游源码构建，最低系统版本与全部非系统依赖会在打包时检查；不使用本机 Homebrew 的引擎作为发布输入。ZIP 包含对应源码、许可证、校验清单和完整安装/升级入口。构建命令不会更新本机已安装的 App 或断开 VPN。

自动更新采用 **Sparkle 2.10.0 + GitHub Releases**，保持每个新版本先征求同意再下载。维护者首次配置签名密钥、生成完整 `.pkg`、签名 appcast 和发布步骤见 [自动更新说明](docs/AUTOMATIC_UPDATES.md)。未配置永久公钥时仅允许本地构建，发布打包会拒绝继续。现有不含该功能的旧版本需要先手动升级一次。

### 从源码全新安装（无需 FortiClient）

先安装 [Homebrew](https://brew.sh/) 和 Apple Command Line Tools，再安装 OpenConnect：

```bash
xcode-select --install
brew install openconnect
```

已有这些工具时跳过对应步骤。然后以普通用户执行：

```bash
git clone https://github.com/org-sweet-night/sn-forti-client-replace.git
cd sn-forti-client-replace
bash scripts/install.sh
```

安装脚本从本机 Homebrew 准备 OpenConnect 与动态库、从源码编译钥匙串工具和 App，然后请求管理员授权，安装到 `/Applications/SN VPN.app` 和 `/Library/Application Support/Local VPN`，并配置受限助手。

**安装过程不连接 VPN，也不要求 FortiClient 配置或 VPN 密码。** 完成后打开 App，按首次使用提示导入或手动创建连接，再按需连接。开机启动与自动连接默认关闭。

脚本检测到已有 App、运行环境或启动项时会停止，保留原状态。若安装中途失败，请先检查已完成的步骤，再按下方维护入口处理，避免覆盖现有配置。

全新安装若在“初始化运行环境”阶段失败，初始化器会清理自己的暂存目录；若已完成初始化、在复制 App 或安装助手时失败，运行环境仍保持未连接状态。确认这是本次未完成的安装后，补齐 App 复制与助手安装即可，无需删除运行环境或重新创建配置；助手安装命令见下方维护章节。

### 构建

仅修改 App 时：

```bash
bash app/build.sh
```

全新安装前，或需要重新准备本地 OpenConnect、动态库和钥匙串工具时，再执行 `bash scripts/prepare-runtime.sh`。该命令只准备仓库内的运行依赖，不会更新系统已安装的运行环境。

产物为 `dist/SN VPN.app`，其中包含签名后的受限助手。构建会执行 App 与助手自检，并校验代码签名。生成的二进制、运行时和本机恢复资料不会提交到仓库。

### 已有安装的升级与清理

`bash scripts/install.sh` 仅用于全新安装。已有安装使用统一升级入口；先准备本次发布的运行依赖与 App：

```bash
bash scripts/prepare-runtime.sh
bash app/build.sh
```

只读核验已安装版本与当前发布产物，允许 VPN 运行时执行：

```bash
bash scripts/update.sh --check
```

仅清理已确认的历史维护残留（不替换组件、不要求断开 VPN）：

```bash
bash scripts/update.sh --cleanup
```

清理先核验当前安装和凭据访问，仅处理固定清单；清理成功不表示已升级到当前发布产物。

升级前先断开 VPN 并退出 FortiReplace，再执行：

```bash
bash scripts/update.sh
```

脚本请求 macOS 管理员授权，成功后重新打开 App。若开启了“自动连接”，打开 App 时会按原设置连接。脚本不主动断开 VPN；检测到活动隧道或运行中的 App 会拒绝升级。

| 项目 | 升级行为 |
| --- | --- |
| App 与 XPC 助手 | 一同替换，校验签名、文件内容及实际助手通信 |
| 后台代码与依赖 | 同步更新 Python 服务脚本、vpnc-script、钥匙串工具、OpenConnect 与动态库 |
| 启动定义与助手授权 | 核对标签、路径及调用方签名，迁移已识别的旧服务定义 |
| 连接配置、状态、钥匙串和登录偏好 | 保留，不作为垃圾删除；升级前后验证已保存凭据可读，但不输出密码 |
| 旧应用与旧动态库 | 新版本验证通过后清理，避免文件叠加覆盖留下旧组件 |
| 已识别的历史维护资料 | 只清理明确列入清单的旧备份目录、验收文件和安装日志 |
| 未知文件 | 保留并报告，不按名称模糊匹配或全盘删除 |

升级将发布输入暂存到系统临时目录，避免外置卷权限阻止管理员安装；正常成功或失败退出会清理该次暂存。事务备份在升级验证成功后删除；失败时恢复已替换组件。被强制终止或回滚失败留下的恢复资料不能当作垃圾直接删除。确认 VPN 已断开、App 已退出后，可执行 `bash scripts/update.sh --recover` 恢复；恢复失败会保留资料并明确报错。

核验范围是本应用管理的安装文件、启动定义及明确的历史残留，不包含 macOS 自行维护的缓存、统一日志、崩溃报告或其他软件。系统中的有效配置、钥匙串和控制锁不是垃圾。

底层 `scripts/install.py --initialize`、`--install-helper` 和 `--upgrade` 保留为维修入口；其中 `--upgrade` 只更新控制脚本和旧服务定义，不是完整升级。日常更新使用 `scripts/update.sh`，避免只替换 App 导致助手授权或运行依赖不一致。

## 版本与构建

菜单栏菜单底部、“退出”上方显示独立版本信息，上下各有分隔线，例如 `版本：1.0.84-abcdef11`。

- 主版本在 `app/version.py` 中从 `1` 开始，仅在重大变化（例如新增 Windows、Linux 支持）时手动升级；开启新主版本时，将 `app/build-number` 重置为 `0`。
- `app/build-number` 保存当前主版本的累计构建号，构建通过版本前置检查后，将加 1 的值写入计数器；此后编译或签名失败也不回退复用，版本分配前失败则不占号。显示格式为 `主版本.构建号整除100.构建号余100-Git短哈希`。
- build 84 显示 `1.0.84`，build 100 显示 `1.1.0`，build 184 显示 `1.1.84`，build 200 显示 `1.2.0`。
- 哈希为构建源码的 Git 提交前 8 位。发布构建应从已提交的源码开始，构建后单独提交构建号文件，因此版本中的源码哈希可以不同于最新的构建记录或文档提交。构建产物不入库。版本脚本检查的 App 源文件存在未提交改动时追加 `-dirty` 标记；仅文档或构建号改变不追加。
- 构建号不以 Git 提交数量计算。只修改文档且不重新构建时，不增加构建号。
- 带自动更新功能的构建以 `CFBundleVersion=主版本.构建号整除100.构建号余100` 作为 Sparkle 的版本比较值，避免主版本升级并重置计数后被误判为旧版。累计计数单独记录在 `SNVPNBuildNumber` 和发布清单的 `build` 中。
- 同一工作区不允许并发构建；构建锁位于 `dist/.build-lock`。异常终止遗留锁时，先确认没有构建进程，再移除该锁目录。

### 已安装版本记录（2026-10-26）

| 项目 | 已核验记录 |
| --- | --- |
| 应用版本 | `1.0.18`（build 18） |
| App 与 ZIP 构建源码 | `65d2d37` |
| 构建号记录提交 | `280e4b2` |
| 正式更新源 | GitHub Release `v1.0.18`；PKG 与 appcast 已签名，公开下载的 appcast 验签通过 |
| 本机安装 | 从 `1.0.16` 经 Sparkle 下载并安装完整 PKG；升级后 `--check` 通过 |
| 受管文件 | 114 个文件；无差异、完整性错误、历史残留或未知同级文件 |
| VPN 恢复 | 系统后台服务实际连接成功，状态为 `connected`，内网探测 `reachable=true` |
| 已通过检查 | 134 项离线测试、原生事件监听和并发自检、版本自检、arm64/macOS 15 依赖检查、App/助手自检、代码签名、PKG 与 appcast 的 Ed25519 签名校验 |

以上是已安装版本的交付记录，不代表跨设备或完整 VPN 业务验收。

本机使用公开签名更新源完成下载、完整 PKG 安装、App 重新启动及 VPN 连接恢复。安装日志确认完整更新校验成功；随后再次执行 `--check`，受管文件和助手授权均通过检查，未发现未完成事务。已有配置与钥匙串条目保留，未执行凭据重新授权。

当前使用 ad-hoc 签名。普通更新不修改密码或钥匙串 ACL，也不应再次要求钥匙串授权；凭据助手必须保持已授权身份。若其身份变化或凭据不可读，停止升级并回滚，不能通过重复弹出授权来完成普通更新。显式的历史凭据维修仅用于维护，先检查现有访问，读取正常时不重复授权。访问控制机制见 [Apple Keychain ACL 文档](https://developer.apple.com/documentation/security/access-control-lists)。

以上验收没有覆盖 macOS 15 全新机器、实际重启或 Sparkle 提示点击到安装的完整交互；不能据此声称这些场景已经通过。

## 验证

离线检查使用模拟服务和凭据，不会实际连接或断开 VPN：

```bash
/usr/bin/python3 -m unittest discover -s tests
```

无需生成新构建号即可检查版本计算：

```bash
/usr/bin/python3 app/version.py --self-test
```

`bash app/build.sh` 会执行版本计算、App 菜单信息项和助手自检，以及代码签名校验；它会分配新构建号。菜单自检不等于实际截图检查。

尚未完成菜单实际截图、新设备安装、重启后的启动链路、所有网关、路由、DNS 或业务服务的完整验收。菜单金锁的探测范围见上文。

## 第三方组件与分发

连接引擎来自 [OpenConnect](https://www.infradead.org/openconnect/)。新安装使用本机 Homebrew 提供的版本，准备脚本会校验其支持 Fortinet 协议。源码仓库不保存生成的二进制。Release ZIP 使用 `scripts/build-release-runtime.sh` 从固定上游源码构建 OpenConnect 与 OpenSSL，并随包提供对应完整源码和许可证；不会分发本机 Homebrew 的依赖副本。

第三方组件及许可证说明见 [THIRD_PARTY_NOTICES.md](docs/THIRD_PARTY_NOTICES.md)。项目自身尚未指定整体开源许可证；第三方组件继续适用各自许可证。

`dist/`、本地运行依赖、缓存、参考资料、运行日志及本地连接配置均已忽略；过时截图、日志和维护恢复资料不作为源码保留。文档和示例使用占位地址，个人账号、真实网关、证书和业务数据应由每位使用者自行配置。
