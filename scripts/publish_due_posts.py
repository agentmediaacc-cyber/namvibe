from dotenv import load_dotenv
load_dotenv('/Users/admin/Desktop/DatingApp/.env', override=True)
from app import _db, initialize_schema_ready
from services.post_service import publish_scheduled_posts
from services.deposit_window import expire
initialize_schema_ready()
with _db() as conn:
    expire(conn)
with _db() as conn:
    publish_scheduled_posts(conn)
print("Scheduled publishing check completed")
