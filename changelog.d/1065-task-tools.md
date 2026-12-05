The bridge, on the participants' VMs and your own machines

- `[backends.claude] task_tools = true` sets `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` in Claude's
  turns and side questions, which brings back the task tools, the source of the status
  message's plan, that Claude Code 2.1.311 leaves out of `-p` for current models (#1065). On
  the pinned release it adds the four tools, and a planning turn showed its plan. The switch
  is off by default for now.
