"""The current gateway guide teaches one clear flow in separate language pages."""

import json
from pathlib import Path

import pytest

from ccfleetd import bilingual
from tests.test_html_document_preservation import Document

GUIDE = Path(__file__).resolve().parents[1] / "docs" / "public-gateway.html"
TARGET = "/docs/library/docs/public-gateway.html"


@pytest.mark.parametrize("language", ["en", "zh"])
def test_current_guide_navigation_and_anchors_are_self_contained(language):
    source = GUIDE.read_text()
    assert bilingual.CSS in source and bilingual.SCRIPT_TAG in source
    assert "data-language-choice" not in source and 'data-language="both"' not in source
    html = bilingual.project_html(source, language, TARGET)
    parsed = Document(html)
    assert not parsed.duplicate_ids
    anchors = {
        "overview",
        "start",
        "choose",
        "urls",
        "failover",
        "privacy",
        "keys",
        "updates",
        "verification",
    }
    assert anchors <= parsed.ids
    assert all(link[1:] in parsed.ids for link in parsed.links if link.startswith("#"))
    assert f'href="/en{TARGET}"' in html and f'href="/zh{TARGET}"' in html
    for removed in (
        "--transport bridge",
        "--legacy-history",
        "CCFLEET_GATEWAY_SSH_KEY_PATH",
        "historical",
        "operator setup",
    ):
        assert removed.lower() not in parsed.text.lower()


def test_shared_runnable_examples_do_not_duplicate_or_expose_operator_configuration():
    commands = "\n".join(Document(GUIDE.read_text()).pre_codes)
    installer = "curl -fsSL https://raw.githubusercontent.com/cdcupt/ccfleet/main/laptop/install.sh"
    assert commands.count(installer + " | bash -s -- --setup") == 1
    assert commands.count(installer + ' | bash\nexport PATH="$HOME/.local/bin:$PATH"') == 1
    assert commands.count("ccfleet gateway setup --slots slot-1234 slot-5678 --routing sticky") == 1
    assert commands.count("ccfleet gateway setup --slots slot-1234 slot-5678 --routing priority") == 1
    assert commands.count("ccfleet claude --slot slot-1234") == 1
    assert commands.count("https://ccfleet.io/v1/messages") == 1
    assert "YOUR_MATCHING_PUBLIC_KEY" not in commands
    assert "CCFLEET_GATEWAY_SSH" not in commands


def test_account_choices_and_saved_url_are_explained_without_adding_accounts():
    text = Document(bilingual.project_html(GUIDE.read_text(), "en", TARGET)).text
    for phrase in (
        "reception desk",
        "seat reserved",
        "Only your own held slots",
        "does not merge credentials or combine plan limits",
        "Fixed",
        "Priority",
        "Sticky",
        "does not add slot-5678 automatically",
        "up to 24 hours",
        "does not start a local HTTP server",
        "not the slot's Claude credential",
        "does not automatically restore an old selection",
    ):
        assert phrase in text
    text_zh = Document(bilingual.project_html(GUIDE.read_text(), "zh", TARGET)).text
    for phrase in (
        "收件前台",
        "账号的座位",
        "只能选择你自己持有的槽位",
        "固定账号",
        "按优先级选择",
        "保持会话账号",
        "最多 24 小时",
        "不表示消息存放在这里",
    ):
        assert phrase in text_zh


def test_safe_failover_and_content_visibility_keep_current_proof_limits():
    text = Document(bilingual.project_html(GUIDE.read_text(), "en", TARGET)).text
    for phrase in (
        "uncertain result is not replayed",
        "After public response headers",
        "even if no visible text",
        "The gateway can read model messages and replies",
        "directly from the laptop",
        "bypass mode",
        "root access",
        "one actual account",
        "not a live second-account pilot",
        "provider approval",
        "native TLS fingerprint parity",
    ):
        assert phrase in text
    text_zh = Document(bilingual.project_html(GUIDE.read_text(), "zh", TARGET)).text
    # Uncertainty is explained as a lost receipt rather than a transport-code catalog.
    assert "回执丢了" in text_zh
    assert "即使还没看到文字" in text_zh
    assert "一个实际账号" in text_zh and "不等于第二个真实账号" in text_zh


def test_public_performance_discloses_single_contributor_aggregates_and_sample_limits():
    source = GUIDE.read_text()
    english = Document(bilingual.project_html(source, "en", TARGET)).text
    chinese = Document(bilingual.project_html(source, "zh", TARGET)).text
    for phrase in (
        "completed-transfer rate, observed relay attempts",
        "average upstream connection time",
        "average time to the first upstream response body byte",
        "average full-transfer time",
        "Each timing has its own sample count",
        "observations of reported traffic, not an active benchmark",
        "at least twenty observed attempts",
        "even if only one Fleet user contributes",
        "total or average can therefore reflect that one user’s traffic",
        "This performance panel does not list names",
        "or per-user or per-slot breakdowns",
        "homepage has a separate public usage ranking",
        "twenty samples; those samples can all come from a single Fleet user",
        "Missing, old or insufficient data stays unavailable",
        "Opening Status does not call a model",
    ):
        assert phrase in english
    for phrase in (
        "传输完成率、观测到的转发尝试次数",
        "连接上游的平均时长",
        "收到上游首个正文响应字节的平均等待时间",
        "完整传输的平均时长",
        "每项计时分别注明样本数量",
        "已上报流量的观测，不是主动运行的基准测试",
        "至少二十次尝试",
        "即使只有一个 Fleet 用户提供了统计",
        "总量或平均值因此可能反映这一个用户的流量",
        "不按用户或槽位分别展示统计",
        "首页另有公开的用量排行",
        "每项计时分别需要二十个样本",
        "这些样本可以全部来自一个 Fleet 用户",
        "数据缺失、过期或不足时，暂不显示数值",
        "打开状态页不会调用模型",
    ):
        assert phrase in chinese
    assert "three contributing Fleet users" not in english
    assert "three contributing accounts" not in english
    assert "三个 Fleet 用户" not in chinese and "三个账号参与" not in chinese


def test_streamed_output_rate_is_observed_delivery_with_independent_samples_and_no_backfill():
    source = GUIDE.read_text()
    english = Document(bilingual.project_html(source, "en", TARGET)).text
    chinese = Document(bilingual.project_html(source, "zh", TARGET)).text
    for phrase in (
        "Streamed output rate combines matched native/bridge observations",
        "without counting gateway traffic twice",
        "summed tokens and summed time",
        "at least two chunks and at least 100 ms",
        "Single-chunk or too-short replies are excluded",
        "buffering can affect the observed rate",
        "excludes the initial wait",
        "thinking or tool output where counted",
        "comparable models and workloads",
        "twenty eligible replies are required independently of the other five metrics",
        "anonymous daily sample counts, output-token totals and delivery-time totals",
        "public output-rate panel shows no input/cache totals",
        "private account-bound seven-day relay file",
        "older traffic is not backfilled",
        "earliest available retained sample day",
    ):
        assert phrase in english
    for phrase in (
        "流式输出速率合并节点上符合条件的原生／桥接观测与 HTTPS 网关观测",
        "从首个到最后一个响应正文分块的时间总和",
        "至少两个分块",
        "至少持续 100 毫秒",
        "单个分块或过短的回复不计入",
        "缓冲可能影响观测到的速率",
        "速率不包含初始等待",
        "思考或工具输出",
        "不依赖另外五项指标",
        "每日样本数、输出 Token 总量和交付时间总和",
        "公开输出速率面板不展示输入或缓存总量",
        "不补填历史流量",
        "现有留存样本的最早日期",
    ):
        assert phrase in chinese


def test_public_usage_ranking_explains_masking_coverage_and_api_equivalent_estimates():
    source = GUIDE.read_text()
    english = Document(bilingual.project_html(source, "en", TARGET)).text
    chinese = Document(bilingual.project_html(source, "zh", TARGET)).text
    for phrase in ("Public measured usage ranking", "common Opus 5.5 API reference",
                   "missing counts are not filled with zero", "valid existing aggregate tokens",
                   "matching priced tokens from model-aware observations", "Full emails and account IDs are never published",
                   "masked member code", "Each dollar value covers the full measured token count",
                   "Masking is not anonymity", "five-minute cache writes $5",
                   "not a Claude subscription bill", "native, bridge and gateway model calls",
                   "no HTTPS migration or model call is needed"):
        assert phrase.lower() in english.lower()
    for phrase in ("公开的观测用量排行", "统一按 Opus 5.5 API 参考价格折算排名", "不把缺失数量补成零",
                   "已有经验证的汇总 Token", "带模型信息观测中匹配的已计价 Token", "绝不展示完整邮箱或账号 ID",
                   "遮盖的用户编号", "没有观测时不显示数字排名",
                   "遮盖不等于匿名", "五分钟缓存写入 $5", "不是 Claude 订阅账单",
                   "原生、桥接与网关模型调用", "不需要迁移到 HTTPS"):
        assert phrase in chinese


@pytest.mark.parametrize("language", ["en", "zh"])
def test_provider_choice_and_manual_original_client_do_not_require_fleet_pairing(language):
    document = Document(bilingual.project_html(GUIDE.read_text(), language, TARGET))
    phrases = (("Sign in to your own Claude account", "does not require a paired Fleet device or the Fleet CLI")
               if language == "en" else ("登录自己的 Claude 账号", "手动配置不要求配对 Fleet 设备，也不要求使用 Fleet CLI"))
    for phrase in phrases:
        assert phrase in document.text
    assert "providers" in document.ids and "keys" in document.ids
    assert not any("devin" in link.lower() for link in document.links)
    assert "ANTHROPIC_BASE_URL=https://ccfleet.io" in document.text
    assert "read -r -s ANTHROPIC_AUTH_TOKEN" in document.text
    assert "export ANTHROPIC_AUTH_TOKEN" in document.text
    assert "env -u ANTHROPIC_API_KEY ANTHROPIC_BASE_URL=https://ccfleet.io" in document.text
    assert "claude --model opus --effort max" in document.text
    assert "ANTHROPIC_AUTH_TOKEN=YOUR_FLEET_CONNECTION_KEY" not in document.text
    assert "unset ANTHROPIC_AUTH_TOKEN" in document.text
    assert "Recorded on October 11, 2026" in document.text if language == "en" else "2026 年 10 月 11 日记录" in document.text


@pytest.mark.parametrize("language", ["en", "zh"])
def test_documentation_index_keeps_manual_setup(language):
    source = GUIDE.with_name("index.html").read_text()
    document = Document(bilingual.project_html(source, language, "/docs/library/docs/index.html"))
    assert ("Anthropic remains the default" if language == "en" else "Anthropic 仍是默认服务") in document.text
    assert "Devin" not in document.text
    assert ("without Fleet pairing" if language == "en" else "无需 Fleet 配对") in document.text
    assert "compatibility is unverified" not in document.text
    assert "兼容性尚待验证" not in document.text
    assert not any("devin" in link.lower() for link in document.links)


@pytest.mark.parametrize("language", ["en", "zh"])
def test_gemini_subscription_guide_separates_pairing_from_the_t3_provider(language):
    title = '<section id="gemini-subscription">'
    source = GUIDE.read_text().split(title, 1)[1].split("</section>", 1)[0]
    page = Document(bilingual.project_html(source, language, TARGET))
    assert "ccfleet pair gemini" in page.pre_codes
    assert "ccfleet update" in page.codes
    assert source.index("laptop/install.sh") < source.index("ccfleet update")
    assert any("laptop/install.sh | bash\n" in code for code in page.pre_codes)
    assert {"ccfleet", "gemini", "--acp", "ccfleet gemini"} <= set(page.codes)
    assert "Local ACP command" in page.text and "Supervised" in page.text
    assert f"https://ccfleet.io/{language}/account/gemini#subscription" in page.links


@pytest.mark.parametrize("language", ["en", "zh"])
def test_workbench_presets_match_the_localized_setup(language):
    repo = GUIDE.parents[1]
    preset = json.loads((repo / "integrations/herdr/programs.json").read_text())
    assert {key: entry["run"] for key, entry in preset["programs"].items()} == {
        "ccfleet-claude": ["ccfleet", "claude"], "ccfleet-gemini": ["ccfleet", "gemini"],
    }
    name = "docs/platform-comparison.html"
    projected = bilingual.project_html((repo / name).read_text(), language, "/docs/library/" + name)
    doc = Document(projected)
    assert "orca-herdr" in doc.ids and "Settings → Quick Commands" in doc.text
    example, = [block for block in doc.pre_codes if '"ccfleet-gemini"' in block]
    assert json.loads(example) == preset
    assert any(link.endswith("/integrations/herdr/programs.json") for link in doc.links)


@pytest.mark.parametrize("language", ["en", "zh"])
def test_guidebook_links_to_verified_windows_setup_and_mac_diagnostics(language):
    from ccfleetd import customer_docs
    from ccfleetd.config import Config

    book = Document(GUIDE.with_name("guidebook.html").read_text())
    index = Document(bilingual.project_html(GUIDE.with_name("index.html").read_text(),
                                            language, "/docs/library/docs/index.html"))
    guide = Document(bilingual.project_html(customer_docs.guide(Config()), language, "/docs/guide"))
    page = Document(bilingual.project_html(GUIDE.read_text(), language, TARGET))
    assert "updates" in book.ids
    for anchor in ("windows", "windows-t3", "gemini-checks", "gemini-subscription"):
        assert anchor in page.ids
        path = f"{TARGET}#{anchor}"
        assert f"/{language}{path}" in book.links
        if anchor in ("windows", "gemini-checks"):
            for linked in (index, guide):
                assert any(link.endswith(path) for link in linked.links)
    install, = [code for code in page.pre_codes if "SHA256SUMS.sig" in code]
    assert install.startswith(". {\n") and install.endswith("\n}")
    assert "/releases/download/windows-v0.2.3" in install
    assert "/windows-v0.2.3/windows/verify.py" in install
    assert install.index(r'py -3 -I "$folder\verify.py"') < install.index("$LASTEXITCODE")
    assert install.index("Signature verification failed") < install.index("function ccfleet")
    assert install.index("function ccfleet") < install.index("ccfleet doctor --online")
    app = r"C:\Users\Example\CCFleet-Windows-0.2.3\ccfleet-windows-0.2.3.pyz"
    assert f"-I\n{app}\nacp\n--model\nfleet-gemini" in page.pre_codes
    assert (f"-I\n{app}\nhost\nwork-mac\n--cwd\n/Users/example/Projects/demo\n"
            "--map-local\nC:\\Projects\\demo\n--\ngemini\n--acp") in page.pre_codes
    assert f"-I\n{app}\ngemini\n--acp" in page.pre_codes
    assert page.pre_codes.index(f"-I\n{app}\ngemini\n--acp") < page.pre_codes.index(
        f"-I\n{app}\nacp\n--model\nfleet-gemini")
    assert "/workspace\n/workspace ~/Projects/demo\n/access\n/skills" in page.pre_codes
    for term in ("0.2.53", "skills/ai-commit/SKILL.md", "ccfleet gemini --editor",
                 "This folder is unavailable for full access", "Denied by user", "agy"):
        assert term in page.text
    for term in (("API charges", "No files are synchronized", "workspace trust")
                 if language == "en" else ("单独计费", "不会自动同步", "工作区信任")):
        assert term in page.text


@pytest.mark.parametrize("language", ["en", "zh"])
def test_windows_install_and_pairing_prompt_match_in_both_guides(language):
    book = Document(GUIDE.with_name("guidebook.html").read_text())
    page = Document(bilingual.project_html(GUIDE.read_text(), language, TARGET))
    assert {"windows-install", "windows-pairing"} <= book.ids
    assert {"windows-pairing", "windows-claude"} <= page.ids
    assert book.pre_codes.index("ccfleet pair gemini") < next(
        i for i, code in enumerate(book.pre_codes) if "laptop/install.sh" in code
    )
    for doc in (book, page):
        for term in ("[Environment]::SystemDirectory", "GetFolderPath('ProgramFiles')",
                     "'OpenSSH'", "'ssh.exe'", "'ssh-keygen.exe'", "-PathType Leaf"):
            assert term in doc.pre_codes[0]
        assert "Program Files" in doc.text
        assert "failed to open ACP" in doc.text
        assert "ProgramData" in doc.codes and "255" in doc.text
        assert "75 秒" in doc.text or "75 seconds" in doc.text
        for command in ("/activity", "/files", "/files src"):
            assert command in doc.codes
        assert "ccfleet pair gemini" in doc.pre_codes
        assert "Paste your Gemini setup code (hidden):" in doc.text
        assert "public_http" in doc.text and "ccfleet setup" in doc.codes
        assert "10 " in doc.text
        assert "agy1-" not in doc.text
        assert not any("--code " in block for block in doc.pre_codes)
        assert "ccfleet host work-mac -- pair gemini" not in doc.pre_codes
        assert "/workspace\n/access\n/skills\n/model" in doc.pre_codes
        assert "ccfleet pair gemini --replace" in doc.codes
        assert any(block.endswith("\ngemini\n--acp") and "host" not in block
                   for block in doc.pre_codes)
    for block in book.pre_codes[:8]:
        assert block in page.pre_codes
    setup, = [block for block in book.pre_codes if "SHA256SUMS.sig" in block]
    resume, = [block for block in book.pre_codes if block.startswith("function ccfleet")]
    setup = setup.replace("\n    ", "\n")
    assert resume in setup
    assert setup.index("Signature verification failed") < setup.index(resume)
