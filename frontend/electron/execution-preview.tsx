// Mount the real route/layout with cached, offline-only test data. This fixture
// verifies recording expansion alongside the real activity log, not a mock layout.
import * as React from 'react';
import { createRoot } from 'react-dom/client';
import { RouterProvider } from '@tanstack/react-router';
import { QueryClientProvider } from '@tanstack/react-query';
import { router } from '../src/router';
import { queryClient } from '../src/lib/queryClient';
import { useAuthStore } from '../src/store/authStore';
import { testCasesQueryKey, testRunDetailQueryKey } from '../src/hooks/useProjectsQueries';

queryClient.setDefaultOptions({ queries: {
  enabled: false, staleTime: Infinity, retry: false,
  refetchOnMount: false, refetchOnWindowFocus: false,
} });
queryClient.setQueryData(['health'], true);
useAuthStore.setState({ token: 'offline-smoke-fixture', user: { id: 'smoke', email: 'smoke@example.invalid' } });

const cases = [
  { id: 'test', test_key: 'TC-001', title: 'Checkout flow', goal: 'Verify checkout.', expected_result: 'Checkout opens.' },
  { id: 'other-test', test_key: 'TC-002', title: 'Other flow', goal: 'Verify navigation.', expected_result: 'Navigation succeeds.' },
];
queryClient.setQueryData(testCasesQueryKey('feature', true), cases);
queryClient.setQueryData(testRunDetailQueryKey('run'), {
  id: 'run', feature_id: 'feature', user_id: 'smoke', provider: 'claude', model: 'fixture',
  status: 'completed', total_tests: 2, passed: 2, failed: 0, skipped: 0,
  created_at: new Date().toISOString(),
  results: cases.map(tc => ({
    id: tc.id + '-result', run_id: 'run', test_case_id: tc.id,
    status: 'passed', conclusion: 'The expected behavior was observed.', steps_executed: 24,
    steps: Array.from({ length: 24 }, (_, i) => ({
      step_number: i + 1, action: 'left_click', type: 'click', success: true,
      description: `Observed test action ${i + 1}. Checked the application response and continued to the next step.`,
    })),
  })),
});

createRoot(document.getElementById('root')!).render(
  <QueryClientProvider client={queryClient}><RouterProvider router={router} /></QueryClientProvider>
);
