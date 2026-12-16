"""Installation instructions shared by the Guide and the signed-in slot pages."""

from .bilingual import bi, label

INSTALL = ("curl -fsSL https://raw.githubusercontent.com/cdcupt/ccfleet/main/"
           "laptop/install.sh | bash")
CLAUDE_SETUP = INSTALL + " -s -- --setup"
CLI_SETUP = INSTALL + '\nexport PATH="$HOME/.local/bin:$PATH"\nccfleet --version'


def copy_pre(code_html: str) -> str:
    """Wrap a runnable command block with an optional, zero-JS-safe copy button."""
    return (
        '<div class="code-box" data-code-box><pre><code>'
        + code_html
        + '</code></pre><button type="button" class="copy-cmd" data-copy-code hidden>'
        + label("Copy", "复制", inline=True)
        + "</button></div>"
    )


def mac_install() -> str:
    return (
        bi(
            '<p>CC Fleet runs in Terminal. On the Mac where you work, press '
            '<kbd>⌘ Space</kbd>, search for <strong>Terminal</strong> and open it. '
            'Paste all three lines and press Return. You need Python 3.9 or later.</p>',
            '<p>CC Fleet 是终端命令，无需先下载桌面应用。在存放项目的 Mac 上按 '
            '<kbd>⌘ 空格</kbd>，搜索并打开<strong>终端</strong>。复制下面三行，一起粘贴后'
            '按回车。需要 Python 3.9 或更高版本。</p>',
        )
        + copy_pre(CLI_SETUP)
        + bi(
            '<p>A version number confirms installation. If a new terminal says '
            '<code>command not found</code>, repeat the <code>export PATH</code> line '
            'or add it to <code>~/.zshrc</code> for future zsh sessions.</p>',
            '<p>看到版本号就表示安装成功。如果新终端提示 <code>command not found</code>，'
            '再运行上面的 <code>export PATH</code> 那一行。使用 zsh 时也可以把这一行加入 '
            '<code>~/.zshrc</code>，让新终端自动生效。</p>',
        )
    )
