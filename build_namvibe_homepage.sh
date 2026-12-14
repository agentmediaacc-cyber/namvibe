#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_DIR="$HOME/Desktop/DatingApp"

cd "$PROJECT_DIR"

echo "Setting up NamVibe homepage..."

mkdir -p templates static/css static/js sql logs

if [ ! -f ".env" ]; then
    echo "ERROR: .env was not found in $PROJECT_DIR"
    echo "Create your .env file before running this script."
    exit 1
fi

cat > requirements.txt <<'EOF'
Flask==3.1.1
python-dotenv==1.1.1
psycopg[binary,pool]>=3.2.10,<4
redis==6.2.0
gunicorn==23.0.0
gevent==25.5.1
supabase==2.17.0
EOF

cat > .gitignore <<'EOF'
.env
.env.*
!.env.example
venv/
.venv/
__pycache__/
*.py[cod]
.pytest_cache/
logs/*.log
.DS_Store
EOF

echo ""
echo "NamVibe project structure ready."
echo ""
echo "To apply the database schema, run:"
echo "  psql \$DATABASE_URL -f sql/homepage_schema.sql"
echo ""
echo "To start the server:"
echo "  python app.py"
echo ""
