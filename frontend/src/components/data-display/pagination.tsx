import { ChevronLeft, ChevronRight } from "lucide-react";

import { Button } from "@/components/ui/button";

interface PaginationProps {
  offset: number;
  limit: number;
  total: number;
  onOffsetChange: (offset: number) => void;
  noun?: string;
}

/** "Showing 1–20 of N" with previous/next, driven by the API's limit/offset/total. */
export function Pagination({ offset, limit, total, onOffsetChange, noun = "items" }: PaginationProps) {
  const first = total === 0 ? 0 : offset + 1;
  const last = Math.min(offset + limit, total);
  return (
    <div className="flex items-center justify-between gap-3 text-[12px] text-fg-3">
      <span>
        {total === 0 ? `No ${noun}` : <>Showing <span className="tabular-nums">{first}–{last}</span> of <span className="tabular-nums">{total}</span></>}
      </span>
      <div className="flex gap-1.5">
        <Button size="sm" variant="ghost" disabled={offset === 0} onClick={() => onOffsetChange(Math.max(0, offset - limit))}>
          <ChevronLeft />
          Previous
        </Button>
        <Button size="sm" variant="ghost" disabled={last >= total} onClick={() => onOffsetChange(offset + limit)}>
          Next
          <ChevronRight />
        </Button>
      </div>
    </div>
  );
}
