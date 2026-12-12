import * as DialogPrimitive from "@radix-ui/react-dialog";
import { Menu } from "lucide-react";
import { createContext, useContext, useState, type ReactNode } from "react";
import { Link, Outlet } from "react-router-dom";

import { SidebarContent } from "@/components/layout/sidebar";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils/cn";

const MobileNavContext = createContext<() => void>(() => undefined);

/** Opens the navigation drawer (below lg, where the sidebar is hidden). */
// eslint-disable-next-line react-refresh/only-export-components
export function useOpenNav(): () => void {
  return useContext(MobileNavContext);
}

/** Sidebar (fixed on desktop, a drawer below lg) + routed page. */
export function AppShell() {
  const [open, setOpen] = useState(false);
  return (
    <MobileNavContext.Provider value={() => setOpen(true)}>
      <div className="flex min-h-full">
        <aside className="sticky top-0 hidden h-dvh w-[272px] shrink-0 border-r border-line bg-bg lg:block">
          <SidebarContent />
        </aside>
        <DialogPrimitive.Root open={open} onOpenChange={setOpen}>
          <DialogPrimitive.Portal>
            <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-fg/30 backdrop-blur-[2px] lg:hidden" />
            <DialogPrimitive.Content className="fixed inset-y-0 left-0 z-50 w-[288px] max-w-[85vw] border-r border-line bg-bg focus:outline-none lg:hidden">
              <DialogPrimitive.Title className="sr-only">Navigation</DialogPrimitive.Title>
              <DialogPrimitive.Description className="sr-only">Main navigation</DialogPrimitive.Description>
              <SidebarContent onNavigate={() => setOpen(false)} />
            </DialogPrimitive.Content>
          </DialogPrimitive.Portal>
        </DialogPrimitive.Root>
        <div className="flex min-w-0 flex-1 flex-col">
          <Outlet />
        </div>
      </div>
    </MobileNavContext.Provider>
  );
}

export interface Crumb {
  label: ReactNode;
  to?: string;
}

/** 48px top bar: breadcrumb on the left, page actions on the right. */
export function TopBar({ crumbs, actions }: { crumbs: Crumb[]; actions?: ReactNode }) {
  const openNav = useContext(MobileNavContext);
  return (
    <header className="sticky top-0 z-30 flex h-14 shrink-0 items-center gap-3 border-b border-line bg-bg/90 px-4 backdrop-blur-md sm:px-6">
      <Button variant="ghost" size="icon-sm" className="lg:hidden" onClick={openNav} aria-label="Open navigation">
        <Menu />
      </Button>
      <nav aria-label="Breadcrumb" className="min-w-0 flex-1">
        <ol className="flex min-w-0 items-center gap-2 text-[14px]">
          {crumbs.map((crumb, index) => {
            const last = index === crumbs.length - 1;
            return (
              <li key={index} className={cn("flex min-w-0 items-center gap-2", !last && "shrink-0 max-sm:hidden")}>
                {crumb.to && !last ? (
                  <Link to={crumb.to} className="truncate text-fg-2 hover:text-fg">
                    {crumb.label}
                  </Link>
                ) : (
                  <span className={cn("truncate", last ? "font-medium text-fg" : "text-fg-2")} aria-current={last ? "page" : undefined}>
                    {crumb.label}
                  </span>
                )}
                {!last && <span className="text-fg-3" aria-hidden>/</span>}
              </li>
            );
          })}
        </ol>
      </nav>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </header>
  );
}

/** Page body: max-width 1200, 24px padding. */
export function PageBody({ children, className, narrow }: { children: ReactNode; className?: string; narrow?: boolean }) {
  return (
    <main className={cn("mx-auto w-full flex-1 px-4 py-8 sm:px-8", narrow ? "max-w-[820px]" : "max-w-[1180px]", className)}>
      {children}
    </main>
  );
}

/** Title row inside the page body. */
export function PageHeading({ title, description, meta, children }: { title: ReactNode; description?: ReactNode; meta?: ReactNode; children?: ReactNode }) {
  return (
    <div className="mb-8 space-y-2">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-[28px] leading-tight font-semibold [font-stretch:88%]">{title}</h1>
        {children}
      </div>
      {meta && <div className="text-fg-2">{meta}</div>}
      {description && <p className="max-w-3xl text-fg-2">{description}</p>}
    </div>
  );
}
