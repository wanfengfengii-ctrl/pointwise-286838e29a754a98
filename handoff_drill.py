import argparse
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dial.http_api import TourRequestHandler, build_http_server, initialize_service

SAMPLES = Path(__file__).resolve().parent / 'samples'


def sample(name):
    return json.loads((SAMPLES / name).read_text(encoding='utf-8'))


@contextmanager
def local_requests(directory):
    service = initialize_service(directory)
    with build_http_server(service) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()

        def post(route, payload, expected_status=200):
            url = f'http://127.0.0.1:{server.server_port}/{route}'
            request = Request(url, data=json.dumps(payload).encode('utf-8'),
                              headers={'Content-Type': 'application/json'})
            try:
                response = urlopen(request, timeout=5)
            except HTTPError as error:
                response = error
            with response:
                body = json.load(response)
                if response.status != expected_status:
                    raise AssertionError(f'{route}: HTTP {response.status}, expected {expected_status}: {body}')
                return body

        try:
            yield post
        finally:
            server.shutdown()
            thread.join()


def assert_fields(actual, expected, path):
    if type(actual) is not type(expected):
        raise AssertionError(f'{path}: expected {expected!r}, got {actual!r}')
    if isinstance(expected, dict):
        for key, value in expected.items():
            if key not in actual:
                raise AssertionError(f'{path}: missing {key}')
            assert_fields(actual[key], value, f'{path}.{key}')
    elif isinstance(expected, list):
        if len(actual) != len(expected):
            raise AssertionError(f'{path}: expected {len(expected)} items, got {len(actual)}')
        for index, (item, value) in enumerate(zip(actual, expected)):
            assert_fields(item, value, f'{path}[{index}]')
    elif actual != expected:
        raise AssertionError(f'{path}: expected {expected!r}, got {actual!r}')


def replay(post, steps):
    for route, payload, status, expected in steps:
        result = post(route, payload, status)
        assert_fields(result, expected, f'{route} {payload}')


def seed(post, fixture):
    for proof in sample('proofs.json'):
        post('proof_table', proof)
    replay(post, fixture['prepare'])


def check_v1(directory, fixture):
    with local_requests(directory) as post:
        seed(post, fixture)
        legacy = post('history_query', {'call_id': 'legacy'})
    with local_requests(directory) as post:
        replay(post, fixture['without_handoff'])
        if post('history_query', {'call_id': 'legacy'}) != legacy:
            raise AssertionError('legacy history changed')
        print(json.dumps({call: post('history_query', {'call_id': call}) for call in ('A', 'B')},
                         ensure_ascii=False))


def check_handoff(directory, fixture, *, prepared=False):
    route, payload, status, expected = fixture['handoff']
    with local_requests(directory) as post:
        if not prepared:
            seed(post, fixture)
        legacy = post('history_query', {'call_id': 'legacy'})
        receipt = post(route, payload, status)
        assert_fields(receipt, expected, route)
        replay(post, fixture['close_source'])
        frozen = post('history_query', {'call_id': 'A'})
    with local_requests(directory) as post:
        if post(route, payload) != receipt:
            raise AssertionError('handoff receipt changed after reopen')
        replay(post, fixture['continue_on_target'])
        if post('history_query', {'call_id': 'A'}) != frozen:
            raise AssertionError('source history changed after target playback')
        if post('history_query', {'call_id': 'legacy'}) != legacy:
            raise AssertionError('legacy history changed')
        b_history = post('history_query', {'call_id': 'B'})
        playback = b_history['playback'][1]
        for entry in b_history['playback']:
            result = post('playback', {'call_id': 'B', 'selection_id': entry['selection_id']})
            if result['playback'] != [entry]:
                raise AssertionError('a target playback does not have its own lookup number')
        if post('selection', {'call_id': 'A', 'selection_id': 1})['playback'] != playback:
            raise AssertionError('origin and target disagree about the playback')
        replay(post, fixture['deadline_cases'])
        print(json.dumps({'handoff': receipt, 'source': frozen, 'target': b_history}, ensure_ascii=False))


class ReadyHandler(TourRequestHandler):
    def do_GET(self):
        if self.path == '/ready':
            self._json(200, {'ready': True})
        else:
            self._json(404, {'error': 'not_found', 'message': 'unknown route'})


def main():
    parser = argparse.ArgumentParser(description='Replay the telephone handoff scenarios')
    commands = parser.add_subparsers(dest='command', required=True)
    serve = commands.add_parser('serve')
    serve.add_argument('--host', choices=['127.0.0.1'], required=True)
    serve.add_argument('--port', type=int, required=True)
    serve.add_argument('--data-dir', type=Path, required=True)
    make_seed = commands.add_parser('seed')
    make_seed.add_argument('directory', type=Path)
    commands.add_parser('check-v1')
    handoff = commands.add_parser('check-handoff')
    handoff.add_argument('--from-v1', type=Path)
    args = parser.parse_args()
    if args.command == 'serve':
        service = initialize_service(args.data_dir)
        with ThreadingHTTPServer((args.host, args.port), ReadyHandler) as server:
            server.service = service
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                return
        return
    fixture = sample('handoff_calls.json')
    if args.command == 'seed':
        if args.directory.exists() and any(args.directory.iterdir()):
            parser.error('seed requires an empty directory')
        with local_requests(args.directory) as post:
            seed(post, fixture)
        print(args.directory.resolve())
    elif args.command == 'check-handoff' and args.from_v1 is not None:
        if not all((args.from_v1 / name).is_file() for name in ('telephone.sqlite3', 'editorial.sqlite3')):
            parser.error('--from-v1 requires both databases produced by seed')
        check_handoff(args.from_v1, fixture, prepared=True)
    else:
        with TemporaryDirectory(prefix='tour-handoff-') as directory:
            if args.command == 'check-v1':
                check_v1(directory, fixture)
            else:
                check_handoff(directory, fixture)


if __name__ == '__main__':
    main()
