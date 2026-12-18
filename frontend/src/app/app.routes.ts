import { Routes } from '@angular/router';

/**
 * Every feature route is lazy via loadComponent and carries a title.
 * Phase 1 ships the dashboard; later phases add their own routes here.
 */
export const routes: Routes = [
  {
    path: '',
    pathMatch: 'full',
    redirectTo: 'dashboard',
  },
  {
    path: 'dashboard',
    title: 'Dashboard · DevForge AI',
    loadComponent: () =>
      import('@features/dashboard/dashboard.component').then(
        (m) => m.DashboardComponent,
      ),
  },
  {
    path: '**',
    title: 'Not found · DevForge AI',
    loadComponent: () =>
      import('@features/not-found/not-found.component').then(
        (m) => m.NotFoundComponent,
      ),
  },
];
