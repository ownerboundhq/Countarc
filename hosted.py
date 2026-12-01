"""Cloud Run entry point. Never serves the demo or starts an ephemeral ledger."""
import os
from urllib.parse import urlsplit, parse_qs
from waitress import serve
from customer_portal import create_app


def validate_database(url):
    if not url:
        raise RuntimeError('Cloud Run requires a persistent PostgreSQL DATABASE_URL')
    parts = urlsplit(url)
    if parts.scheme not in ('postgresql', 'postgres'):
        raise RuntimeError('Countarc requires PostgreSQL, not MySQL')
    if '-pooler.' in (parts.hostname or ''):
        raise RuntimeError('Use a direct database endpoint for session-level advisory locks')
    if os.getenv('COUNTARC_SERVERLESS_DB') == 'yes':
        if parse_qs(parts.query).get('sslmode', [''])[0] not in ('require', 'verify-ca', 'verify-full'):
            raise RuntimeError('Serverless PostgreSQL requires TLS')


def run():
    if os.getenv('K_SERVICE'):
        validate_database(os.getenv('DATABASE_URL'))
    os.environ.setdefault('COUNTARC_CUSTOMER_DATA', '/tmp/countarc')
    serve(create_app(), host='0.0.0.0', port=int(os.getenv('PORT', '8080')), threads=4)


if __name__ == '__main__':
    run()

