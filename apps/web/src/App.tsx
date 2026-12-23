import { Route, Routes } from 'react-router-dom';
import { AppLayout } from './components/Layout';
import { DashboardPage } from './pages/DashboardPage';
import { TopicsPage } from './pages/TopicsPage';
import { TopicDetailPage } from './pages/TopicDetailPage';
import { SimulationPage } from './pages/SimulationPage';
import { SessionPage } from './pages/SessionPage';
import { ReviewsPage } from './pages/ReviewsPage';
import { ReviewDetailPage } from './pages/ReviewDetailPage';
import { ModelsPage } from './pages/ModelsPage';
import { BenchmarksPage } from './pages/BenchmarksPage';
import { NoiseLabPage } from './pages/NoiseLabPage';
import { NotFoundPage } from './pages/NotFoundPage';

export default function App() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        <Route index element={<DashboardPage />} />
        <Route path="topics" element={<TopicsPage />} />
        <Route path="topics/:topicId" element={<TopicDetailPage />} />
        <Route path="simulation" element={<SimulationPage />} />
        <Route path="reviews" element={<ReviewsPage />} />
        <Route path="reviews/:sessionId" element={<ReviewDetailPage />} />
        <Route path="models" element={<ModelsPage />} />
        <Route path="benchmarks" element={<BenchmarksPage />} />
        <Route path="benchmarks/noise" element={<NoiseLabPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
      <Route path="sessions/:sessionId" element={<SessionPage />} />
    </Routes>
  );
}
