import { Routes, Route } from 'react-router-dom'
import { Header } from './components/Header'
import { HomePage } from './pages/HomePage'
import { SpeakersPage } from './pages/SpeakersPage'
import { SeriesPage } from './pages/SeriesPage'
import { SeriesDetailPage } from './pages/SeriesDetailPage'
import { PipelineLessonPage } from './pages/PipelineLessonPage'
import { SplitPage } from './pages/SplitPage'

function App() {
  return (
    <div className="kt-page">
      <Header />
      <main className="kt-main">
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/speakers" element={<SpeakersPage />} />
          <Route path="/series" element={<SeriesPage />} />
          <Route path="/series/:seriesId" element={<SeriesDetailPage />} />
          <Route path="/pipeline/lessons/:lessonId" element={<PipelineLessonPage />} />
          <Route path="/pipeline/split/:lessonId?" element={<SplitPage />} />
        </Routes>
      </main>
    </div>
  )
}

export default App
