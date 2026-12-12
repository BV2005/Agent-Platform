import { Boxes } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { toast } from "sonner";

import { PageBody, PageHeading, TopBar } from "@/components/layout/app-shell";
import { EmptyState, ErrorState } from "@/components/shared/states";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useAgent, useCreateAgent, useUpdateAgent } from "@/features/agents/api";
import { AgentForm } from "@/features/agents/agent-form";
import { useModels } from "@/features/models/api";
import { parseId } from "@/lib/utils/route";
import type { AgentCreate } from "@/types/api";

const FORM_ID = "agent-form";

function FormSkeleton() {
  return (
    <div className="space-y-4" aria-busy="true">
      {[0, 1, 2].map((i) => (
        <Skeleton key={i} className="h-40 w-full rounded-md" />
      ))}
    </div>
  );
}

function NoModels() {
  return (
    <EmptyState
      icon={Boxes}
      title="No models in the catalog"
      description="The server's model catalog is empty, so there is nothing to configure an agent with."
    />
  );
}

export function NewAgentPage() {
  const navigate = useNavigate();
  const models = useModels();
  const create = useCreateAgent();

  const submit = async (body: AgentCreate) => {
    const agent = await create.mutateAsync(body);
    toast.success(`Created ${agent.name}`);
    navigate(`/agents/${agent.id}`);
  };

  return (
    <>
      <TopBar
        crumbs={[{ label: "Agents", to: "/agents" }, { label: "New agent" }]}
        actions={
          <>
            <Button variant="ghost" asChild>
              <Link to="/agents">Cancel</Link>
            </Button>
            <Button variant="primary" type="submit" form={FORM_ID} loading={create.isPending} disabled={!models.data?.length}>
              Create agent
            </Button>
          </>
        }
      />
      <PageBody narrow>
        <PageHeading title="New agent" description="Pick a model, write its instructions and tune generation." />
        {models.isPending ? (
          <FormSkeleton />
        ) : models.isError ? (
          <ErrorState error={models.error} onRetry={() => void models.refetch()} />
        ) : models.data.length === 0 ? (
          <NoModels />
        ) : (
          <>
            <AgentForm formId={FORM_ID} models={models.data} onSubmit={submit} />
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="ghost" asChild>
                <Link to="/agents">Cancel</Link>
              </Button>
              <Button variant="primary" type="submit" form={FORM_ID} loading={create.isPending}>
                Create agent
              </Button>
            </div>
          </>
        )}
      </PageBody>
    </>
  );
}

export function EditAgentPage() {
  const id = parseId(useParams().agentId);
  const navigate = useNavigate();
  const agent = useAgent(id);
  const models = useModels();
  const update = useUpdateAgent(id);

  const submit = async (body: AgentCreate) => {
    // The version the form was built from (it is re-created when updated_at changes): if the
    // agent was saved elsewhere since, the server refuses instead of overwriting that save.
    const saved = await update.mutateAsync({ ...body, expected_updated_at: agent.data?.updated_at });
    toast.success(`Saved ${saved.name}`);
    navigate(`/agents/${id}`);
  };

  const name = agent.data?.name ?? `Agent ${id}`;
  const ready = agent.data && models.data;

  return (
    <>
      <TopBar
        crumbs={[{ label: "Agents", to: "/agents" }, { label: name, to: `/agents/${id}` }, { label: "Edit" }]}
        actions={
          <>
            <Button variant="ghost" asChild>
              <Link to={`/agents/${id}`}>Cancel</Link>
            </Button>
            <Button variant="primary" type="submit" form={FORM_ID} loading={update.isPending} disabled={!ready}>
              Save changes
            </Button>
          </>
        }
      />
      <PageBody narrow>
        <PageHeading title={`Edit ${name}`} description="Changes apply to future runs. Past executions keep the configuration they ran with." />
        {agent.isError ? (
          <ErrorState error={agent.error} onRetry={() => void agent.refetch()} />
        ) : models.isError ? (
          <ErrorState error={models.error} onRetry={() => void models.refetch()} />
        ) : !ready ? (
          <FormSkeleton />
        ) : models.data.length === 0 ? (
          <NoModels />
        ) : (
          <>
            <AgentForm key={agent.data.updated_at} formId={FORM_ID} agent={agent.data} models={models.data} onSubmit={submit} />
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="ghost" asChild>
                <Link to={`/agents/${id}`}>Cancel</Link>
              </Button>
              <Button variant="primary" type="submit" form={FORM_ID} loading={update.isPending}>
                Save changes
              </Button>
            </div>
          </>
        )}
      </PageBody>
    </>
  );
}
