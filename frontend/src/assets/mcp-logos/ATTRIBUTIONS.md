# MCP app logos: sources

The marks on the MCP settings app cards (web: these SVGs; iOS: the same files in ios/IntelliStock/Resources/Assets.xcassets/McpLogos). Every product name and mark
here is a trademark of its owner, used only to identify that product. Each file
is one colour, so it takes the text colour like the app's other glyphs. All are
bundled; nothing is fetched at run time. An app without a mark here shows its
initials.

iOS draws these through CoreSVG, which misreads arc flags written without
separators (`a1 1 0 01.5.5`), so keep path data spaced (`a1 1 0 0 1 .5 .5`).

| File | Product | Source |
| --- | --- | --- |
| claudecode.svg | Claude Code | simple-icons 16.39.0, CC0 1.0: https://github.com/simple-icons/simple-icons/blob/16.39.0/icons/claudecode.svg (simple-icons cites https://code.claude.com) |
| claude.svg | Claude Desktop and claude.ai | simple-icons 16.39.0, CC0 1.0: https://github.com/simple-icons/simple-icons/blob/16.39.0/icons/claude.svg (cites https://claude.ai) |
| codex.svg | Codex CLI | Lobe Icons, @lobehub/icons-static-svg 1.107.0, MIT: https://github.com/lobehub/lobe-icons (https://cdn.jsdelivr.net/npm/@lobehub/icons-static-svg@1.107.0/icons/codex.svg). The same cloud and prompt as the Codex app icon OpenAI ships (icon-codex-light.png in the ChatGPT macOS app). |
| openai.svg | ChatGPT | OpenAI brand assets, https://openai.com/brand: OAI_OpenAI-Blossom_White.svg in https://cdn.openai.com/brand/openai-logos.zip. viewBox cropped to the mark, fill removed. |
| cursor.svg | Cursor | simple-icons 16.39.0, CC0 1.0: https://github.com/simple-icons/simple-icons/blob/16.39.0/icons/cursor.svg (cites https://cursor.com/brand) |
| visualstudiocode.svg | VS Code | Microsoft's Visual Studio Code icons (2021-06-21), https://code.visualstudio.com/brand: the outline (mask) path of vscode.svg in https://code.visualstudio.com/assets/branding/visual-studio-code-icons.zip |
| googlegemini.svg | Gemini CLI | simple-icons 16.39.0, CC0 1.0: https://github.com/simple-icons/simple-icons/blob/16.39.0/icons/googlegemini.svg (cites https://gemini.google.com) |
| jarvis.svg | Jarvis | Drawn for this app from the JarvisCopilot app icon (the operator's jarvis-copilot repository, ios_app/JarvisCopilot/Assets.xcassets/AppIcon.appiconset/Icon-App-1024x1024@1x.png): the sphere and its two interlinked loops. |
| modelcontextprotocol.svg | Other app (any MCP client) | simple-icons 16.39.0, CC0 1.0: https://github.com/simple-icons/simple-icons/blob/16.39.0/icons/modelcontextprotocol.svg (cites https://github.com/modelcontextprotocol/docs) |
