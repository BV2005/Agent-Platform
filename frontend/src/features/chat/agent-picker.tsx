import { Check, ChevronDown, Plus } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { AgentMark } from "@/components/chat/agent-mark";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils/cn";
import type { AgentRead } from "@/types/api";

/** Which agent answers the next message: a compact chip that opens a list of your agents. */
export function AgentPicker({
  agents,
  value,
  onChange,
  disabled,
  label = "Answering agent",
}: {
  agents: AgentRead[];
  value: AgentRead | undefined;
  onChange: (agent: AgentRead) => void;
  disabled?: boolean;
  label?: string;
}) {
  const navigate = useNavigate();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        disabled={disabled}
        aria-label={value ? `${label}: ${value.name}. Change agent` : "Choose an agent"}
        className={cn(
          "flex h-9 min-w-0 items-center gap-2 rounded-full border border-line py-1 pr-2.5 pl-1 text-left text-[13.5px] transition-colors",
          "hover:border-line-strong hover:bg-raised disabled:pointer-events-none disabled:opacity-60 data-[state=open]:bg-raised",
        )}
      >
        {value ? <AgentMark id={value.id} name={value.name} size="md" className="rounded-full" /> : <span className="size-7 rounded-full bg-raised" />}
        <span className="min-w-0 truncate font-medium">{value?.name ?? "Choose an agent"}</span>
        {value && <span className="hidden truncate text-fg-3 sm:inline">{value.model}</span>}
        <ChevronDown className="size-3.5 shrink-0 text-fg-3" aria-hidden />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" side="top" className="max-h-[min(420px,60vh)] w-72 overflow-y-auto">
        <DropdownMenuLabel>{label}</DropdownMenuLabel>
        {agents.map((agent) => (
          <DropdownMenuItem key={agent.id} onSelect={() => onChange(agent)} className="gap-2.5 py-2">
            <AgentMark id={agent.id} name={agent.name} size="md" />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-medium text-fg">{agent.name}</span>
              <span className="block truncate text-[12.5px] text-fg-3">{agent.model}</span>
            </span>
            {agent.id === value?.id && <Check className="text-accent" aria-label="Selected" />}
          </DropdownMenuItem>
        ))}
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => navigate("/agents/new")} className="py-2">
          <Plus /> New agent
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
