"""Real Filegnos service for tests with an isolated home."""
import threading


class FilegnosService:
    """Start a real reader in the test's temporary HOME and stop it before cleanup."""

    def serve(self, *roots, enrich=False):
        from filegnos import Index
        from filegnos.ipc import IndexServer

        writer = self.enterContext(Index())
        for root in roots:
            writer.scan(root)
        if enrich:
            writer.enrich()
        reader = self.enterContext(Index(read_only=True))
        server = self.enterContext(IndexServer(reader))
        stop = threading.Event()
        thread = threading.Thread(target=server.serve_forever, args=(stop,), daemon=True)
        thread.start()

        def shutdown():
            stop.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())

        self.addCleanup(shutdown)
        return writer
