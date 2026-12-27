import { createBrowserRouter, createRoutesFromElements, Route, RouterProvider } from 'react-router-dom';
import { AppLayout } from './components/Layout';
import { DashboardPage } from './pages/DashboardPage';
import { TopicsArea, TopicsPage } from './pages/TopicsPage';
import { TopicDetailPage } from './pages/TopicDetailPage';
import { SimulationPage } from './pages/SimulationPage';
import { SessionPage } from './pages/SessionPage';
import { ReviewsPage } from './pages/ReviewsPage';
import { ReviewDetailPage } from './pages/ReviewDetailPage';
import { ModelsPage } from './pages/ModelsPage';
import { BenchmarksPage } from './pages/BenchmarksPage';
import { NoiseLabPage } from './pages/NoiseLabPage';
import { NotFoundPage } from './pages/NotFoundPage';

const router = createBrowserRouter(createRoutesFromElements(
    <>
      <Route element={<AppLayout />}>
        <Route index element={<DashboardPage />} />
        <Route path="topics" element={<TopicsArea />}>
          <Route index element={<TopicsPage />} />
          <Route path=":topicId" element={<TopicDetailPage />} />
        </Route>
        <Route path="simulation" element={<SimulationPage />} />
        <Route path="reviews" element={<ReviewsPage />} />
        <Route path="reviews/:sessionId" element={<ReviewDetailPage />} />
        <Route path="models" element={<ModelsPage />} />
        <Route path="benchmarks" element={<BenchmarksPage />} />
        <Route path="benchmarks/noise" element={<NoiseLabPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
      <Route path="sessions/:sessionId" element={<SessionPage />} />
    </>
));

export default function App() {
  return <RouterProvider router={router} />;
}
