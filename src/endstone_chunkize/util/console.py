from endstone.command import CommandSenderWrapper

from endstone_chunkize.util.text import describe_message


class Console:
    def __init__(self, server):
        self.server = server
        self.output = []
        self.errors = []
        self.sender = CommandSenderWrapper(
            server.command_sender,
            on_message=self.output.append,
            on_error=self.errors.append,
        )

    def run(self, command_line):
        self.output.clear()
        self.errors.clear()
        try:
            handled = self.server.dispatch_command(self.sender, command_line)
        except Exception:
            return False
        return handled and not self.errors

    def text(self):
        return " ".join(describe_message(message) for message in (*self.output, *self.errors)).lower()
