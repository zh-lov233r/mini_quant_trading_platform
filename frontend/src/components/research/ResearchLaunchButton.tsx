import { WorkspaceDialog } from '@/components/workspace/WorkspaceDialog';
import { useI18n } from '@/i18n/provider';
import { researchMessages } from '@/i18n/messages/research';
import ResearchCreateForm from './ResearchCreateForm';

export default function ResearchLaunchButton({sourceType,sourceId,sourceName,sourceVersion}:{sourceType:'strategy'|'backtest';sourceId:string;sourceName:string;sourceVersion:number}) {
  const { locale } = useI18n(); const m = researchMessages[locale];
  return <WorkspaceDialog layer={1400} triggerLabel={m[sourceType]} title={m.create} size='form'>
    <ResearchCreateForm source={{ type: sourceType, id: sourceId, name: sourceName, version: sourceVersion }} />
  </WorkspaceDialog>;
}
