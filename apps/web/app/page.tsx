import { Suspense } from "react";
import { Workspace, WorkspaceLoading } from "../components/workspace";

export default function Page() {
  return (
    <Suspense fallback={<WorkspaceLoading />}>
      <Workspace />
    </Suspense>
  );
}
