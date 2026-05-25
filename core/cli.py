import shutil
from typing import List, Optional
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.auto_suggest import AutoSuggest, Suggestion
from prompt_toolkit.document import Document
from prompt_toolkit.buffer import Buffer
from prompt_toolkit import print_formatted_text

from core.cli_chat import CliChat


BANNER = r"""
   __  ___ _____ ___    _____ __        __
  /  |/  // ___// _ \  / ___// /_  ___ / /_
 / /|_/ / \__ \/ ___/ / /__ / __ \/ _ \ __/
/_/  /_/ /___/_/    \____//_/ /_/\__/\__/
       Model Context Protocol  +  Anthropic Claude
"""

META_COMMANDS = [
    (":help", "Show this menu"),
    (":docs", "List documents exposed by the MCP server"),
    (":prompts", "List slash-prompts exposed by the MCP server"),
    (":tools", "List tools across every connected MCP server"),
    (":clear", "Clear the screen"),
    (":reset", "Clear chat history (start a fresh conversation)"),
    (":quit", "Exit the chat (Ctrl+C also works)"),
]


class CommandAutoSuggest(AutoSuggest):
    def __init__(self, prompts: List):
        self.prompts = prompts
        self.prompt_dict = {prompt.name: prompt for prompt in prompts}

    def get_suggestion(
        self, buffer: Buffer, document: Document
    ) -> Optional[Suggestion]:
        text = document.text

        if not text.startswith("/"):
            return None

        parts = text[1:].split()

        if len(parts) == 1:
            cmd = parts[0]

            if cmd in self.prompt_dict:
                prompt = self.prompt_dict[cmd]
                return Suggestion(f" {prompt.arguments[0].name}")

        return None


class UnifiedCompleter(Completer):
    def __init__(self):
        self.prompts = []
        self.prompt_dict = {}
        self.resources = []

    def update_prompts(self, prompts: List):
        self.prompts = prompts
        self.prompt_dict = {prompt.name: prompt for prompt in prompts}

    def update_resources(self, resources: List):
        self.resources = resources

    def get_completions(self, document, complete_event):
        text = document.text
        text_before_cursor = document.text_before_cursor

        if "@" in text_before_cursor:
            last_at_pos = text_before_cursor.rfind("@")
            prefix = text_before_cursor[last_at_pos + 1 :]

            for resource_id in self.resources:
                if resource_id.lower().startswith(prefix.lower()):
                    yield Completion(
                        resource_id,
                        start_position=-len(prefix),
                        display=resource_id,
                        display_meta="Resource",
                    )
            return

        if text.startswith("/"):
            parts = text[1:].split()

            if len(parts) <= 1 and not text.endswith(" "):
                cmd_prefix = parts[0] if parts else ""

                for prompt in self.prompts:
                    if prompt.name.startswith(cmd_prefix):
                        yield Completion(
                            prompt.name,
                            start_position=-len(cmd_prefix),
                            display=f"/{prompt.name}",
                            display_meta=prompt.description or "",
                        )
                return

            if len(parts) == 1 and text.endswith(" "):
                cmd = parts[0]

                if cmd in self.prompt_dict:
                    for id in self.resources:
                        yield Completion(
                            id,
                            start_position=0,
                            display=id,
                        )
                return

            if len(parts) >= 2:
                doc_prefix = parts[-1]

                for resource in self.resources:
                    if "id" in resource and resource["id"].lower().startswith(
                        doc_prefix.lower()
                    ):
                        yield Completion(
                            resource["id"],
                            start_position=-len(doc_prefix),
                            display=resource["id"],
                        )
                return


class CliApp:
    def __init__(self, agent: CliChat):
        self.agent = agent
        self.resources = []
        self.prompts = []

        self.completer = UnifiedCompleter()

        self.command_autosuggester = CommandAutoSuggest([])

        self.kb = KeyBindings()

        @self.kb.add("/")
        def _(event):
            buffer = event.app.current_buffer
            if buffer.document.is_cursor_at_the_end and not buffer.text:
                buffer.insert_text("/")
                buffer.start_completion(select_first=False)
            else:
                buffer.insert_text("/")

        @self.kb.add("@")
        def _(event):
            buffer = event.app.current_buffer
            buffer.insert_text("@")
            if buffer.document.is_cursor_at_the_end:
                buffer.start_completion(select_first=False)

        @self.kb.add(" ")
        def _(event):
            buffer = event.app.current_buffer
            text = buffer.text

            buffer.insert_text(" ")

            if text.startswith("/"):
                parts = text[1:].split()

                if len(parts) == 1:
                    buffer.start_completion(select_first=False)
                elif len(parts) == 2:
                    arg = parts[1]
                    if (
                        "doc" in arg.lower()
                        or "file" in arg.lower()
                        or "id" in arg.lower()
                    ):
                        buffer.start_completion(select_first=False)

        self.history = InMemoryHistory()
        self.style = Style.from_dict(
            {
                "prompt": "bold #5fafff",
                "prompt.symbol": "bold #ffaf00",
                "banner": "bold #ff5fd7",
                "tagline": "italic #8a8a8a",
                "status": "#5fd7af",
                "status.label": "bold #5fd7af",
                "status.dim": "#6c6c6c",
                "panel.border": "#444444",
                "panel.title": "bold #ffaf00",
                "panel.body": "#dddddd",
                "menu.cmd": "bold #87ffaf",
                "menu.desc": "#bcbcbc",
                "warn": "bold #ff5f5f",
                "ok": "bold #5fd7af",
                "completion-menu.completion": "bg:#222222 #ffffff",
                "completion-menu.completion.current": "bg:#444444 #ffffff",
            }
        )
        self.session = PromptSession(
            completer=self.completer,
            history=self.history,
            key_bindings=self.kb,
            style=self.style,
            complete_while_typing=True,
            complete_in_thread=True,
            auto_suggest=self.command_autosuggester,
        )

    async def initialize(self):
        await self.refresh_resources()
        await self.refresh_prompts()
        self._print_banner()
        self._print_status()
        self._print_help()

    async def refresh_resources(self):
        try:
            self.resources = await self.agent.list_docs_ids()
            self.completer.update_resources(self.resources)
        except Exception as e:
            print(f"Error refreshing resources: {e}")

    async def refresh_prompts(self):
        try:
            self.prompts = await self.agent.list_prompts()
            self.completer.update_prompts(self.prompts)
            self.command_autosuggester = CommandAutoSuggest(self.prompts)
            self.session.auto_suggest = self.command_autosuggester
        except Exception as e:
            print(f"Error refreshing prompts: {e}")

    def _term_width(self) -> int:
        try:
            return max(40, min(shutil.get_terminal_size().columns, 100))
        except Exception:
            return 80

    def _hr(self, char: str = "─") -> str:
        return char * self._term_width()

    def _print(self, formatted):
        print_formatted_text(FormattedText(formatted), style=self.style)

    def _print_banner(self):
        self._print([("class:banner", BANNER)])
        self._print(
            [("class:tagline", "  Talk to Claude. Pull docs with @. Run server prompts with /. Meta-commands start with :\n")]
        )

    def _print_status(self):
        model = getattr(self.agent.claude_service, "model", "?")
        n_docs = len(self.resources)
        n_prompts = len(self.prompts)
        n_clients = len(self.agent.clients)
        self._print(
            [
                ("class:status.label", "  ● "),
                ("class:status", f"model "),
                ("class:status.dim", f"{model}"),
                ("class:status", "   servers "),
                ("class:status.dim", f"{n_clients}"),
                ("class:status", "   docs "),
                ("class:status.dim", f"{n_docs}"),
                ("class:status", "   prompts "),
                ("class:status.dim", f"{n_prompts}\n"),
            ]
        )

    def _print_panel(self, title: str, body: str):
        width = self._term_width()
        top = "╭─ " + title + " " + "─" * max(0, width - len(title) - 4) + "╮"
        bot = "╰" + "─" * (width - 2) + "╯"
        self._print([("class:panel.border", top + "\n")])
        for line in body.splitlines() or [""]:
            self._print([("class:panel.body", "  " + line + "\n")])
        self._print([("class:panel.border", bot + "\n")])

    def _print_help(self):
        self._print([("class:panel.title", "\n  📖 Menu\n")])
        for cmd, desc in META_COMMANDS:
            self._print(
                [
                    ("class:menu.cmd", f"    {cmd:<10}"),
                    ("class:menu.desc", f" {desc}\n"),
                ]
            )
        self._print(
            [
                ("class:tagline", "\n  Tips: "),
                ("", "type "),
                ("class:menu.cmd", "@"),
                ("", " to mention a doc, "),
                ("class:menu.cmd", "/"),
                ("", " to run a server prompt, Tab to autocomplete.\n\n"),
            ]
        )

    def _print_docs(self):
        if not self.resources:
            self._print([("class:warn", "  ⚠  No documents available from the MCP server.\n\n")])
            return
        body = "\n".join(f"📄 @{doc_id}" for doc_id in self.resources)
        self._print_panel("📚 Documents", body)
        print()

    def _print_prompts(self):
        if not self.prompts:
            self._print([("class:warn", "  ⚠  No prompts registered on the MCP server.\n\n")])
            return
        lines = []
        for p in self.prompts:
            desc = (p.description or "").strip().splitlines()[0] if p.description else ""
            lines.append(f"⚡ /{p.name}  —  {desc}")
        self._print_panel("🪄 Prompts", "\n".join(lines))
        print()

    async def _print_tools(self):
        from core.tools import ToolManager
        tools = await ToolManager.get_all_tools(self.agent.clients)
        if not tools:
            self._print([("class:warn", "  ⚠  No tools registered on any connected MCP server.\n\n")])
            return
        lines = []
        for t in tools:
            desc = (t.get("description") or "").strip().splitlines()[0]
            lines.append(f"🔧 {t['name']}  —  {desc}")
        self._print_panel("🛠  Tools", "\n".join(lines))
        print()

    def _print_response(self, response: str):
        self._print([("class:panel.title", "\n  🤖 Claude\n")])
        self._print([("class:panel.border", "  " + self._hr() + "\n")])
        for line in (response or "").splitlines() or [""]:
            self._print([("class:panel.body", "  " + line + "\n")])
        self._print([("class:panel.border", "  " + self._hr() + "\n\n")])

    async def _handle_meta(self, cmd: str) -> bool:
        head = cmd.strip().lower()
        if head in (":q", ":quit", ":exit"):
            self._print([("class:ok", "\n  👋  Bye.\n")])
            raise EOFError
        if head in (":h", ":help", ":?"):
            self._print_help()
            return True
        if head == ":clear":
            print("\033[2J\033[H", end="")
            self._print_banner()
            self._print_status()
            return True
        if head == ":reset":
            self.agent.messages.clear()
            self._print([("class:ok", "  ✅  Conversation history cleared.\n\n")])
            return True
        if head == ":docs":
            await self.refresh_resources()
            self._print_docs()
            return True
        if head == ":prompts":
            await self.refresh_prompts()
            self._print_prompts()
            return True
        if head == ":tools":
            await self._print_tools()
            return True
        return False

    def _prompt_fragments(self):
        return FormattedText(
            [
                ("class:prompt.symbol", "❯ "),
                ("class:prompt", "you "),
                ("class:status.dim", "» "),
            ]
        )

    async def run(self):
        while True:
            try:
                user_input = await self.session.prompt_async(
                    self._prompt_fragments(), style=self.style
                )
                if not user_input.strip():
                    continue

                if user_input.strip().startswith(":"):
                    if await self._handle_meta(user_input):
                        continue
                    self._print(
                        [("class:warn", f"  ⚠  Unknown meta-command: {user_input.strip()}  (try :help)\n\n")]
                    )
                    continue

                self._print([("class:status.dim", "  …thinking\n")])
                response = await self.agent.run(user_input)
                self._print_response(response)

            except (KeyboardInterrupt, EOFError):
                break
