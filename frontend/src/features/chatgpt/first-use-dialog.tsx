import { Button } from "@/components/ui/button";
import { Dialog, DialogClose, DialogContent } from "@/components/ui/dialog";
import { MANAGE_USAGE_URL, markChatGPTNoticeSeen } from "@/features/chatgpt/api";


/**
 * The one-time notice OpenAI asks for after a user first signs in with ChatGPT plan usage.
 * Controlled by the caller; closing it records that this user has seen it in this browser.
 */
export function ChatGPTFirstUseDialog({ userId, open, onClose }: { userId: number; open: boolean; onClose: () => void }) {
  const close = () => {
    markChatGPTNoticeSeen(userId);
    onClose();
  };
  return (
    <Dialog open={open} onOpenChange={(next) => !next && close()}>
      <DialogContent
        title="You're using your ChatGPT plan"
        description="OpenAI models you run here now count against your ChatGPT plan's usage, not an API bill."
        footer={
          <DialogClose asChild>
            <Button variant="primary" onClick={close}>Got it</Button>
          </DialogClose>
        }
      >
        <ul className="list-disc space-y-1.5 pl-5 text-[13px] text-fg-2">
          <li>Only models your plan offers are listed: sync them on the Models page.</li>
          <li>Your plan's limits apply. When you reach one, runs stop until it resets.</li>
          <li>
            See what you've used in{" "}
            <a href={MANAGE_USAGE_URL} target="_blank" rel="noreferrer" className="underline underline-offset-2">
              ChatGPT usage settings
            </a>
            .
          </li>
        </ul>
      </DialogContent>
    </Dialog>
  );
}
