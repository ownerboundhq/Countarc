"""Cloud Run entry point. Never serves the demo or starts an ephemeral ledger."""
import os
from waitress import serve
from customer_portal import create_app


def run():
    if os.getenv('K_SERVICE') and not os.getenv('DATABASE_URL'):
        raise RuntimeError('Cloud Run requires a persistent DATABASE_URL')
    os.environ.setdefault('COUNTARC_CUSTOMER_DATA', '/tmp/countarc')
    serve(create_app(), host='0.0.0.0', port=int(os.getenv('PORT', '8080')), threads=4)


if __name__ == '__main__':
    run()
