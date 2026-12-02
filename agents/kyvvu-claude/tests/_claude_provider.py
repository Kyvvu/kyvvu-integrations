"""Deterministic local Messages endpoint for real Claude Code acceptance."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


class Provider:
    def __init__(self, command):
        owner = self
        self.requests = 0

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers['content-length'])))
                owner.requests += 1
                used = any(isinstance(m.get('content'), list) and any(
                    p.get('type') == 'tool_result' for p in m['content']
                ) for m in data.get('messages', []))
                part = {'type': 'text', 'text': 'recovered'} if used else {
                    'type': 'tool_use', 'id': 'native-call', 'name': 'Bash', 'input': {'command': command},
                }
                message = {'id': 'native-message', 'type': 'message', 'role': 'assistant', 'model': data['model'],
                           'content': [part], 'stop_reason': 'end_turn' if used else 'tool_use', 'stop_sequence': None,
                           'usage': {'input_tokens': 10, 'output_tokens': 10}}
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream' if data.get('stream') else 'application/json')
                self.end_headers()
                if not data.get('stream'):
                    self.wfile.write(json.dumps(message).encode())
                    return

                def emit(event, value):
                    self.wfile.write(f'event: {event}\ndata: {json.dumps(value)}\n\n'.encode())
                    self.wfile.flush()

                emit('message_start', {'type': 'message_start', 'message': {
                    **message, 'content': [], 'stop_reason': None,
                }})
                empty = {**part, **({'input': {}} if not used else {'text': ''})}
                emit('content_block_start', {'type': 'content_block_start', 'index': 0, 'content_block': empty})
                delta = {'type': 'text_delta', 'text': part['text']} if used else {
                    'type': 'input_json_delta', 'partial_json': json.dumps(part['input']),
                }
                emit('content_block_delta', {'type': 'content_block_delta', 'index': 0, 'delta': delta})
                emit('content_block_stop', {'type': 'content_block_stop', 'index': 0})
                emit('message_delta', {'type': 'message_delta', 'delta': {
                    'stop_reason': message['stop_reason'], 'stop_sequence': None,
                }, 'usage': {'output_tokens': 10}})
                emit('message_stop', {'type': 'message_stop'})

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}'

    def close(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
