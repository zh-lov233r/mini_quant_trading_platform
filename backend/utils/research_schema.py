"""Print/review additive research DDL; --apply is an explicit deployment operation."""
import argparse
from sqlalchemy import inspect, text
from sqlalchemy.schema import CreateTable,CreateIndex
from sqlalchemy.dialects import postgresql
from src.core.db import engine
from src.models.tables import (ResearchProject,ResearchTopic,ResearchPlan,ResearchStep,AITask,ResearchConclusion,
    ResearchOperation,ResearchAudit,ResearchWorkerHeartbeat,ParameterExploration,ResearchRetention,StrategyVersionEvent,
    ResearchPortfolioRun)
MODELS=(ResearchPortfolioRun,ResearchProject,ResearchTopic,ResearchPlan,ResearchStep,AITask,ResearchConclusion,ResearchOperation,ResearchAudit,ResearchWorkerHeartbeat,ParameterExploration,ResearchRetention,StrategyVersionEvent)


def ddl():
    parts=[]
    for model in MODELS:
        parts.append(str(CreateTable(model.__table__,if_not_exists=True).compile(dialect=postgresql.dialect())).strip()+';')
        for index in sorted(model.__table__.indexes,key=lambda x:x.name):
            parts.append(str(CreateIndex(index,if_not_exists=True).compile(dialect=postgresql.dialect()))+';')
    parts.append('''CREATE OR REPLACE FUNCTION protect_approved_research_plan() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.approved_at IS NOT NULL AND (NEW.spec IS DISTINCT FROM OLD.spec OR NEW.snapshot IS DISTINCT FROM OLD.snapshot OR NEW.approved_at IS DISTINCT FROM OLD.approved_at OR NEW.topic_id IS DISTINCT FROM OLD.topic_id OR NEW.revision IS DISTINCT FROM OLD.revision) THEN
    RAISE EXCEPTION 'approved research plans are immutable';
  END IF;
  RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS research_plan_immutable ON research_plans;
CREATE TRIGGER research_plan_immutable BEFORE UPDATE ON research_plans FOR EACH ROW EXECUTE FUNCTION protect_approved_research_plan();''')
    return '\n'.join(line.rstrip() for line in '\n\n'.join(parts).splitlines())+'\n'


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--sql',action='store_true');parser.add_argument('--apply',action='store_true');args=parser.parse_args()
    if args.sql:print(ddl(),end="");return
    with engine.connect() as c:
        print('target',dict(c.execute(text('SELECT current_database() AS database,current_schema() AS schema,inet_server_port() AS port')).mappings().one()))
        existing=inspect(c).get_table_names()
        print('missing_tables',[m.__tablename__ for m in MODELS if m.__tablename__ not in existing])
        c.rollback()
        if args.apply:
            with c.begin():c.execute(text(ddl()))
            print('additive_schema_applied')

if __name__=='__main__':main()
