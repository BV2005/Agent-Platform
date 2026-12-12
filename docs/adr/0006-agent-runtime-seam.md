# ADR 0006 - Agent status/output are an interface, not a simulation

**Status:** accepted

**Context.** AGENT-07/08 require status and output *interfaces* for future execution monitoring, and the
spec forbids implying execution has occurred.

**Decision.** `AgentRuntime` is a `Protocol`; Phase 1 wires `NullAgentRuntime`, which always reports
`status="unavailable"`, `execution_enabled=false`, `available=false`, `output=null`, with an explicit message.
The endpoints still enforce ownership (404 for other users' agents).

**Consequences.** Phase 2 supplies a real runtime behind the same contract; no placeholder "idle/completed"
values can mislead clients today.
