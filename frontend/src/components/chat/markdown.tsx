import { Check, Copy } from "lucide-react";
import { memo, type ComponentPropsWithoutRef, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

import { useCopy } from "@/components/data-display/code-block";
import { cn } from "@/lib/utils/cn";

/**
 * A model answer rendered from Markdown.
 *
 * Safe by construction: react-markdown builds React elements and never injects HTML, and raw
 * HTML in the answer is shown as text (no rehype-raw). Link targets go through react-markdown's
 * URL filter, which drops `javascript:` and other unsafe schemes.
 */
export const Markdown = memo(function Markdown({ children, className }: { children: string; className?: string }) {
  return (
    <div className={cn("prose-answer", className)}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={COMPONENTS}>
        {children}
      </ReactMarkdown>
    </div>
  );
});

const COMPONENTS: Components = {
  a: ({ href, title, children }) => (
    <a href={href} title={title} target="_blank" rel="noopener noreferrer nofollow">
      {children}
    </a>
  ),
  pre: ({ children }) => <CodeFence>{children}</CodeFence>,
};

/** A fenced code block: language name, copy button, horizontal scroll instead of wrapping. */
function CodeFence({ children }: { children: ReactNode }) {
  const child = Array.isArray(children) ? children[0] : children;
  const props = (child as { props?: ComponentPropsWithoutRef<"code"> } | undefined)?.props ?? {};
  const language = /language-([\w+-]+)/.exec(props.className ?? "")?.[1];
  const text = String(props.children ?? "").replace(/\n$/, "");
  const { copied, copy } = useCopy();
  return (
    <div className="my-[0.9em] overflow-hidden rounded-md border border-line bg-code">
      <div className="flex h-9 items-center justify-between gap-2 border-b border-line pr-1.5 pl-3.5 text-[12.5px] text-fg-2">
        <span>{language ?? "Code"}</span>
        <button
          type="button"
          onClick={() => void copy(text)}
          className="inline-flex h-7 items-center gap-1.5 rounded-sm px-2 text-fg-2 transition-colors hover:bg-raised hover:text-fg"
        >
          {copied ? <Check className="size-3.5" aria-hidden /> : <Copy className="size-3.5" aria-hidden />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="m-0 overflow-x-auto px-3.5 py-3 font-mono text-[13px] leading-relaxed">
        <code>{text}</code>
      </pre>
    </div>
  );
}
