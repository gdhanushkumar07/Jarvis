class FakeLLM:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def complete_text(self, task, system, user, tier="quality"):
        self.calls.append((task, system, user, tier))
        response = next(self.responses)
        if isinstance(response, Exception):
            raise response
        return response

    def complete_json(self, task, system, user, schema, tier="fast"):
        return schema.model_validate_json(self.complete_text(task, system, user, tier))


class FakeTelegram:
    def __init__(self):
        self.messages = []

    async def send_message(self, chat_id, text):
        self.messages.append((chat_id, text))
        return len(self.messages)
