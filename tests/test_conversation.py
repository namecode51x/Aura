import unittest

from aura.conversation import ConversationMemory


class ConversationMemoryTests(unittest.TestCase):
    def test_exchange_is_kept_in_order(self):
        memory = ConversationMemory()
        memory.add_exchange("es hora de trabajar", "Listo, VS Code abierto.")
        self.assertEqual(
            memory.messages(),
            [{"role": "user", "content": "es hora de trabajar"},
             {"role": "assistant", "content": "Listo, VS Code abierto."}])

    def test_history_never_starts_with_assistant(self):
        # varios proveedores rechazan arrancar con 'assistant'
        memory = ConversationMemory(max_turns=2)
        memory.add_exchange("uno", "respuesta uno")
        memory.add_exchange("dos", "respuesta dos")
        memory.add_exchange("tres", "respuesta tres")
        history = memory.messages()
        self.assertTrue(history)
        self.assertEqual(history[0]["role"], "user")
        self.assertEqual(history[-1]["content"], "respuesta tres")

    def test_empty_and_blank_messages_are_ignored(self):
        memory = ConversationMemory()
        memory.add_user("   ")
        memory.add_assistant("")
        self.assertEqual(len(memory), 0)

    def test_long_messages_are_truncated(self):
        memory = ConversationMemory(max_message_chars=50)
        memory.add_user("x" * 200)
        content = memory.messages()[0]["content"]
        self.assertLessEqual(len(content), 50)
        self.assertTrue(content.endswith("…"))

    def test_char_budget_keeps_the_newest_turns(self):
        memory = ConversationMemory(max_turns=10, max_history_chars=200)
        for index in range(10):
            memory.add_user(f"mensaje {index} " + "z" * 40)
        history = memory.messages()
        self.assertLess(len(history), 10)
        self.assertIn("mensaje 9", history[-1]["content"])

    def test_messages_returns_a_copy(self):
        memory = ConversationMemory()
        memory.add_user("hola")
        snapshot = memory.messages()
        snapshot[0]["content"] = "mutado"
        self.assertEqual(memory.messages()[0]["content"], "hola")

    def test_clear(self):
        memory = ConversationMemory()
        memory.add_exchange("hola", "hey")
        memory.clear()
        self.assertEqual(memory.messages(), [])


if __name__ == "__main__":
    unittest.main()
