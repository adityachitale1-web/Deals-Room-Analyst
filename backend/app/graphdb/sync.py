"""Push the local copy of every deal graph into Neo4j.

    cd backend && python -m app.graphdb.sync

Use it after an Aura Free instance was paused for over 30 days and deleted:
create a new instance, update NEO4J_* in backend/.env, and run this.
"""
from app.graphdb.store import get_graph

if __name__ == "__main__":
    g = get_graph()
    print(g.status())
    print(g.sync_all())
