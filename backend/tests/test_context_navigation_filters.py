from datetime import UTC, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4
from pydantic import ValidationError
from sqlalchemy import select
from backend.tests import test_codex_research as fixtures
from src.models.tables import Strategy, ResearchProject, ResearchTaskDraft, ResearchConclusion, AITask, ResearchTopic
from src.research import context_service as c, projects as p, service as r
from src.research.context_schemas import ContextSearchFilters, DocumentInput, DocumentUpdate


class ContextNavigationTests(TestCase):
    setUp = fixtures.ChatTests.setUp
    tearDown = fixtures.ChatTests.tearDown

    def test_filters_before_pagination_and_exact_selection(self):
        start = datetime(2025, 1, 1, tzinfo=UTC)
        rows = [Strategy(strategy_key=f'filter-{i}', name=f'Filter {i}', strategy_type='trend' if i % 2 else 'mean_reversion',
            version=2 if i > 2 else 1, created_at=start + timedelta(days=i), params={'signal': {}, 'risk': {}, 'execution': {}}) for i in range(24)]
        self.db.add_all(rows); self.db.flush()
        filters = ContextSearchFilters(strategy_type='trend', version=2, created_from=start+timedelta(days=5), created_before=start+timedelta(days=12))
        page = c.search_objects(self.db, 'strategy', limit=2, offset=2, filters=filters)
        self.assertEqual(page['total'], 4)
        self.assertEqual([x['title'] for x in page['items']], ['Filter 7', 'Filter 5'])
        selected = [{'kind': 'strategy', 'id': str(rows[7].id)}]
        page = c.search_objects(self.db, 'strategy', filters=filters.model_copy(update={'selection':'added','selected':ContextSearchFilters(selected=selected).selected}))
        self.assertEqual([x['title'] for x in page['items']], ['Filter 7'])
        filters = ContextSearchFilters(selection='unadded', selected=selected)
        self.assertEqual(c.search_objects(self.db, 'strategy', filters=filters)['total'],23)
        self.assertIsNotNone(page['items'][0]['created_at'])

    def test_historical_document_selection_never_selects_current_revision(self):
        first = c.save_document(self.db,'topic',self.topic,DocumentInput(kind='markdown',title='v1',content='old'),'first')
        c.save_document(self.db,'topic',self.topic,DocumentUpdate(base_revision=1,title='v2',content='new'),'second',first['id'])
        filters = ContextSearchFilters(selection='added',selected=[{'kind':'document','id':first['id'],'revision':1}])
        self.assertEqual(c.search_objects(self.db,'document',filters=filters)['total'],0)
        self.assertEqual(c.search_objects(self.db,'document',filters=ContextSearchFilters(version=2))['items'][0]['title'],'v2')

    def test_invisible_candidates_do_not_inflate_count_or_empty_page(self):
        for i in range(3):
            self.db.add(Strategy(strategy_key=f'visible-{i}',name=str(i),strategy_type='trend',params={},version=1))
        self.db.flush()
        def resolve(db, ref, scope):
            row = db.get(Strategy,UUID(ref['id']))
            if row.name == '1': raise r.ResearchError('sealed_holdout','hidden',403)
            return {'reference':ref,'title':row.name,'summary':{},'status':'ready'},ref
        with patch.object(c,'_resolve',side_effect=resolve):
            page=c.search_objects(self.db,'strategy',limit=1,offset=1)
        self.assertEqual((page['total'],len(page['items'])),(2,1))

    def test_filter_validation_and_bounded_references(self):
        for payload in [{'version':0},{'created_from':'2025-01-01T00:00:00'},
            {'created_from':'2025-02-01T00:00:00Z','created_before':'2025-01-01T00:00:00Z'},
            {'selected':[{'kind':'strategy','id':str(uuid4())} for _ in range(41)]}]:
            with self.assertRaises(ValidationError): ContextSearchFilters(**payload)
        with self.assertRaises(r.ResearchError): c.search_objects(self.db,'strategy_type',filters=ContextSearchFilters(version=1))

    def test_navigation_titles_follow_visible_progress_without_writes(self):
        project = self.db.get(ResearchProject,self.project_id)
        project.goal = 'Investigate robustness. Keep the full objective.'
        self.db.flush()
        self.assertEqual(p.navigation_projections(self.db,[project])[project.id]['navigation_title'],'Investigate robustness.')
        start = datetime(2025,1,1,tzinfo=UTC)
        draft = ResearchTaskDraft(project_id=project.id,initial_text='question',proposal={'title':'Explore trend robustness。More detail'},subjects=[],updated_at=start)
        self.db.add(draft);self.db.add(ResearchTaskDraft(project_id=project.id,initial_text='unfinished',subjects=[],proposal=None,updated_at=start+timedelta(days=3)));self.db.flush()
        self.assertEqual(p.navigation_projections(self.db,[project])[project.id]['navigation_title'],'Explore trend robustness。')
        task=self.db.scalar(select(AITask).where(AITask.topic_id==self.topic))
        conclusion=ResearchConclusion(topic_id=self.topic,task_id=task.id,text='Costs remove the advantage。Details',evidence_refs=[],created_at=start+timedelta(days=1))
        self.db.add(conclusion);self.db.flush()
        expected='Costs remove the advantage。'
        self.assertEqual(p.detail(self.db,project.id)['project']['navigation_title'],expected)
        self.assertEqual(p.list_projects(self.db)['items'][0]['navigation_title'],expected)
        with patch('src.services.research_read_service.conclusion_previews',return_value={}):
            self.assertEqual(p.navigation_projections(self.db,[project])[project.id]['navigation_title'],'Explore trend robustness。')
        self.assertFalse(self.db.dirty)
        # Original drafts no longer contribute once their topic moves to another project.
        other=ResearchProject(name='Other',goal='Other goal',background='',scope='',revision=1)
        self.db.add(other);self.db.flush()
        draft.topic_id=self.topic;self.db.get(ResearchTopic,self.topic).project_id=other.id;self.db.flush()
        self.assertEqual(p.navigation_projections(self.db,[project])[project.id]['navigation_title'],'Investigate robustness.')
