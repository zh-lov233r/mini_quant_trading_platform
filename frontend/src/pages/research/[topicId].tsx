import { useRouter } from 'next/router';
import ResearchTopicWorkspace from '@/components/research/ResearchTopicWorkspace';
export default function ResearchTopicPage() {
  const router = useRouter();
  return <ResearchTopicWorkspace key={String(router.query.topicId || '')} />;
}
