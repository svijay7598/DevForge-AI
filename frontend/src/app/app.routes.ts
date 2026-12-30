import { Routes } from "@angular/router";

import { authGuard, guestGuard } from "@core/guards/auth.guard";
import { requirePermission } from "@core/guards/permission.guard";
import { RAG_INSPECT } from "@models/diagnostics.models";
import { REQUIREMENT_READ } from "@models/requirements.models";

/**
 * Two halves.
 *
 * The public auth screens render bare, and `guestGuard` bounces a signed-in
 * user out of them. Everything else is a child of the shell layout route, so
 * the sidebar and topbar exist exactly where they are usable, and `authGuard`
 * runs once for the whole group.
 *
 * The guards are a navigation aid, not the security boundary: the API
 * re-authorises every request.
 */
export const routes: Routes = [
  {
    path: "login",
    title: "Sign in · DevForge AI",
    canActivate: [guestGuard],
    loadComponent: () =>
      import("@features/auth/login.component").then((m) => m.LoginComponent),
  },
  {
    path: "register",
    title: "Create account · DevForge AI",
    canActivate: [guestGuard],
    loadComponent: () =>
      import("@features/auth/register.component").then(
        (m) => m.RegisterComponent,
      ),
  },
  {
    path: "",
    canActivate: [authGuard],
    loadComponent: () =>
      import("@core/layout/shell.component").then((m) => m.ShellComponent),
    children: [
      {
        path: "",
        pathMatch: "full",
        redirectTo: "dashboard",
      },
      {
        path: "dashboard",
        title: "Dashboard · DevForge AI",
        loadComponent: () =>
          import("@features/dashboard/dashboard.component").then(
            (m) => m.DashboardComponent,
          ),
      },
      {
        path: "projects",
        children: [
          {
            path: "",
            pathMatch: "full",
            title: "Projects · DevForge AI",
            loadComponent: () =>
              import("@features/projects/project-list.component").then(
                (m) => m.ProjectListComponent,
              ),
          },
          {
            // Before ':id', or 'new' would be read as a project id.
            path: "new",
            title: "New project · DevForge AI",
            loadComponent: () =>
              import("@features/projects/project-form.component").then(
                (m) => m.ProjectFormComponent,
              ),
          },
          {
            path: ":id",
            title: "Project · DevForge AI",
            loadComponent: () =>
              import("@features/projects/project-detail.component").then(
                (m) => m.ProjectDetailComponent,
              ),
          },
          {
            path: ":id/edit",
            title: "Edit project · DevForge AI",
            loadComponent: () =>
              import("@features/projects/project-form.component").then(
                (m) => m.ProjectFormComponent,
              ),
          },
          {
            // Chat lives under the project for the same reason documents
            // do: a question only means something inside one corpus.
            path: ":id/chat",
            title: "Ask the documents · DevForge AI",
            loadComponent: () =>
              import("@features/rag/chat.component").then(
                (m) => m.ChatComponent,
              ),
          },
          {
            // Documents are listed under their project, because that is the
            // only scope in which the list means anything.
            path: ":id/documents",
            title: "Documents · DevForge AI",
            loadComponent: () =>
              import("@features/documents/document-list.component").then(
                (m) => m.DocumentListComponent,
              ),
          },
        ],
      },
      {
        // The sidebar's phase-4 entry. Chat itself is project-scoped; this
        // screen only picks which project to ask.
        path: "chat",
        pathMatch: "full",
        title: "Ask the documents · DevForge AI",
        loadComponent: () =>
          import("@features/rag/chat-hub.component").then(
            (m) => m.ChatHubComponent,
          ),
      },
      {
        path: "documents",
        pathMatch: "full",
        title: "Documents · DevForge AI",
        loadComponent: () =>
          import("@features/documents/document-hub.component").then(
            (m) => m.DocumentHubComponent,
          ),
      },
      {
        // Owner-only. The guard keeps a user who cannot use the page from
        // landing on one whose every request would 403; the server is what
        // actually refuses them.
        path: "rag-pipeline",
        pathMatch: "full",
        title: "RAG pipeline · DevForge AI",
        canActivate: [requirePermission(RAG_INSPECT)],
        loadComponent: () =>
          import("@features/diagnostics/rag-pipeline.component").then(
            (m) => m.RagPipelineComponent,
          ),
      },
      {
        // Requirements are listed project by project, like documents, but
        // the picker lives inside the page: a reviewer works through one
        // project's list and then moves to the next.
        path: "requirements",
        pathMatch: "full",
        title: "Requirements · DevForge AI",
        canActivate: [requirePermission(REQUIREMENT_READ)],
        loadComponent: () =>
          import("@features/requirements/requirements.component").then(
            (m) => m.RequirementsComponent,
          ),
      },
      {
        // A document is addressable on its own: it already knows its
        // project, so a citation can link straight to it without the
        // caller having to know where it lives.
        path: "documents/:id",
        title: "Document · DevForge AI",
        loadComponent: () =>
          import("@features/documents/document-detail.component").then(
            (m) => m.DocumentDetailComponent,
          ),
      },
      {
        path: "**",
        title: "Not found · DevForge AI",
        loadComponent: () =>
          import("@features/not-found/not-found.component").then(
            (m) => m.NotFoundComponent,
          ),
      },
    ],
  },
];
