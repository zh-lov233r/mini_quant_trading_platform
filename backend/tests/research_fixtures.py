from src.models.tables import ResearchProject


def create_project(db):
    project = ResearchProject(name='Research fixture', goal='Exercise the research contract', background='', scope='')
    db.add(project)
    db.flush()
    return project.id
