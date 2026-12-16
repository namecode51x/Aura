import unittest

from aura.intents import (CONFIRM_THRESHOLD, IntentResult, TaskIntent,
                          build_messages, parse_intent)


class ParseIntentTests(unittest.TestCase):
    def test_plain_create_with_date(self):
        raw = ('{"action": "create_task", "title": "probar vyncs", '
               '"due_phrase": "tomorrow 2 pm", "confidence": 0.92}')
        result = parse_intent(raw)
        self.assertIsNotNone(result)
        self.assertEqual(result.action, "create_task")
        task = result.task
        assert task is not None
        self.assertEqual(task.title, "probar vyncs")
        self.assertEqual(task.due_phrase, "tomorrow 2 pm")
        self.assertFalse(task.needs_confirmation)      # 0.92 >= threshold

    def test_fenced_and_prefixed_json(self):
        raw = ('Seguro. ```json\n{"action": "complete_task", '
               '"target_query": "gimnasio", "confidence": 0.8}\n``` '
               "ahi lo tienes")
        result = parse_intent(raw)
        assert result is not None
        self.assertEqual(result.action, "complete_task")
        assert result.task is not None
        self.assertEqual(result.task.target_query, "gimnasio")

    def test_unknown_action_rejected(self):
        raw = '{"action": "delete_all_tasks", "confidence": 0.99}'
        self.assertIsNone(parse_intent(raw))

    def test_create_without_title_rejected(self):
        raw = '{"action": "create_task", "confidence": 0.9}'
        self.assertIsNone(parse_intent(raw))

    def test_complete_without_target_rejected(self):
        raw = '{"action": "complete_task", "confidence": 0.9}'
        self.assertIsNone(parse_intent(raw))

    def test_launch_app_parse(self):
        raw = '{"action": "launch_app", "app_name": "Spotify", ' \
              '"confidence": 0.9}'
        result = parse_intent(raw)
        assert result is not None
        self.assertEqual(result.action, "launch_app")
        assert result.task is not None
        self.assertEqual(result.task.app_name, "spotify")   # minusculas
        self.assertEqual(result.task.arg, "")

    def test_launch_app_with_extra_arg(self):
        raw = ('{"action": "launch_app", "app_name": "spotify", '
               '"arg": "https://open.spotify.com/playlist/x", '
               '"confidence": 0.9}')
        result = parse_intent(raw)
        assert result is not None
        assert result.task is not None
        self.assertEqual(result.task.app_name, "spotify")
        self.assertEqual(result.task.arg, "https://open.spotify.com/playlist/x")

    def test_launch_app_without_name_or_arg_rejected(self):
        raw = '{"action": "launch_app", "confidence": 0.9}'
        self.assertIsNone(parse_intent(raw))

    def test_open_url_parse(self):
        raw = ('{"action": "open_url", '
               '"arg": "https://www.youtube.com/watch?v=dQw4w9WgXcQ", '
               '"confidence": 0.9}')
        result = parse_intent(raw)
        assert result is not None
        self.assertEqual(result.action, "open_url")
        assert result.task is not None
        self.assertEqual(result.task.arg,
                         "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    def test_open_url_without_arg_rejected(self):
        raw = '{"action": "open_url", "confidence": 0.9}'
        self.assertIsNone(parse_intent(raw))

    def test_media_parse_and_from_bad_kind(self):
        result = parse_intent('{"action": "media", "kind": "volume_up"}')
        assert result is not None
        self.assertEqual(result.action, "media")
        assert result.task is not None
        self.assertEqual(result.task.kind, "volume_up")
        # kind inventado => rechazado
        self.assertIsNone(
            parse_intent('{"action": "media", "kind": "explorar"}'))
        self.assertIsNone(parse_intent('{"action": "media"}'))

    def test_close_app_parse(self):
        result = parse_intent(
            '{"action": "close_app", "app_name": "spotify"}')
        assert result is not None
        assert result.task is not None
        self.assertEqual(result.task.app_name, "spotify")
        # apuntar a una app sin nombre => rechazado
        self.assertIsNone(parse_intent('{"action": "close_app"}'))

    def test_web_search_parse(self):
        result = parse_intent(
            '{"action": "web_search", "arg": "el clima de hoy"}')
        assert result is not None
        assert result.task is not None
        self.assertEqual(result.task.arg, "el clima de hoy")
        self.assertIsNone(parse_intent('{"action": "web_search"}'))

    def test_play_music_parse(self):
        result = parse_intent(
            '{"action": "play_music", "arg": "blinding lights"}')
        assert result is not None
        assert result.task is not None
        self.assertEqual(result.task.arg, "blinding lights")
        # tambien con title (modelo variable)
        result = parse_intent(
            '{"action": "play_music", "title": "bad bunny"}')
        assert result is not None
        self.assertIsNone(parse_intent('{"action": "play_music"}'))

    def test_notion_note_can_use_a_page_name_without_saying_notion(self):
        result = parse_intent(
            '{"action": "notion_write", "page_name": "libro universal", '
            '"arg": "idea para Aura", "confidence": 0.9}')
        self.assertIsNotNone(result)
        assert result is not None and result.task is not None
        self.assertEqual(result.task.page_name, "libro universal")
        from aura.brain import Brain
        command = Brain._command_for(result)
        self.assertEqual(command.intent, "notion_note")
        self.assertEqual(command.arg, "idea para Aura")
        self.assertEqual(command.slots["target"], "libro universal")

    def test_notion_note_without_body_can_still_keep_its_destination(self):
        result = parse_intent(
            '{"action": "notion_write", "page_name": "libro universal", '
            '"confidence": 0.9}')
        self.assertIsNotNone(result)

    def test_prompts_mention_new_actions(self):
        from aura import intents
        self.assertIn("launch_app", intents.SYSTEM_PROMPT)
        self.assertIn("open_url", intents.SYSTEM_PROMPT)
        self.assertIn("open_map", intents.SYSTEM_PROMPT)
        self.assertIn("show_aura", intents.SYSTEM_PROMPT)
        self.assertIn("launch_app", intents.STREAM_SYSTEM_PROMPT)
        self.assertIn("open_url", intents.STREAM_SYSTEM_PROMPT)
        self.assertIn("open_map", intents.STREAM_SYSTEM_PROMPT)
        self.assertIn("show_aura", intents.STREAM_SYSTEM_PROMPT)
        self.assertIn("sinónimos", intents.SYSTEM_PROMPT)
        self.assertIn("coloquialismos", intents.STREAM_SYSTEM_PROMPT)
        self.assertIn("libro universal", intents.SYSTEM_PROMPT)
        self.assertIn("page_name", intents.STREAM_SYSTEM_PROMPT)

    def test_open_map_parse_and_command_mapping(self):
        from aura.brain import Brain
        result = parse_intent(
            '{"action": "open_map", "confidence": 0.95}')
        self.assertIsNotNone(result)
        assert result is not None and result.task is not None
        self.assertEqual(result.action, "open_map")
        self.assertEqual(result.task.action, "open_map")
        command = Brain._command_for(result)
        self.assertEqual(command.intent, "open_map")
        self.assertEqual(command.arg, "")

    def test_show_aura_parse_and_command_mapping(self):
        from aura.brain import Brain
        result = parse_intent(
            '{"action": "show_aura", "confidence": 0.95}')
        self.assertIsNotNone(result)
        assert result is not None and result.task is not None
        self.assertEqual(result.action, "show_aura")
        self.assertEqual(result.task.action, "show_aura")
        command = Brain._command_for(result)
        self.assertEqual(command.intent, "show_aura")
        self.assertEqual(command.arg, "")

    def test_no_json_returns_none(self):
        self.assertIsNone(parse_intent("lo siento, no entendi"))
        self.assertIsNone(parse_intent(""))
        self.assertIsNone(parse_intent('{ unclosed'))

    def test_chat_action_with_reply(self):
        raw = ('{"action": "chat", "reply": "que descanses, bro", '
               '"confidence": 0.88}')
        result = parse_intent(raw)
        assert result is not None
        self.assertEqual(result.reply_text, "que descanses, bro")
        self.assertTrue(result.action == "chat")
        assert result.task is not None
        self.assertIn("reply", result.task.extra)

    def test_bad_confidence_clamped(self):
        raw = ('{"action": "chat", "reply": "ok", "confidence": "nueve"}')
        result = parse_intent(raw)
        assert result is not None
        self.assertEqual(result.confidence, 0.5)      # documented fallback

    def test_needs_confirmation_when_low_confidence(self):
        raw = ('{"action": "create_task", "title": "algo", '
               '"confidence": 0.55}')
        result = parse_intent(raw)
        assert result is not None and result.task is not None
        self.assertEqual(result.confidence, 0.55)
        self.assertTrue(result.task.needs_confirmation)
        self.assertLess(CONFIRM_THRESHOLD, 0.75)


class BuildMessagesTests(unittest.TestCase):
    def test_seedless_system_prompt_lists_actions(self):
        messages = build_messages("hola")
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("create_task", messages[0]["content"])
        self.assertEqual(messages[1]["content"], "hola")

    def test_conversation_prompt_is_warm_without_claiming_humanity(self):
        prompt = build_messages("hola")[0]["content"]
        self.assertIn("refinado", prompt)
        self.assertIn("dirígete a él como «señor»", prompt)
        self.assertIn("en inglés, usa «sir»", prompt)
        self.assertIn("No inventes datos personales", prompt)

    def test_custom_personality_cannot_replace_aura_identity(self):
        messages = build_messages(
            "hello", persona_prompt="Use a casual tone and call me Justin.")
        system = messages[0]["content"]
        self.assertIn("Use a casual tone and call me Justin.", system)
        self.assertIn("asistente personal de escritorio mujer", system)
        self.assertIn("Identidad invariable", system)
        self.assertIn("confirmaciones", system)

    def test_stream_prompt_is_natural_and_honest_about_actions(self):
        from aura.intents import build_stream_messages

        prompt = build_stream_messages("abre Brave")[0]["content"]
        self.assertIn("no finjas ser una persona", prompt)
        self.assertIn("no imites personajes", prompt)
        self.assertIn("si no se ejecuto y verifico", prompt)

    def test_voice_turn_adds_spoken_style_only_for_microphone(self):
        from aura.intents import build_stream_messages

        text_prompt = build_messages("hola")[0]["content"]
        voice_prompt = build_messages("hola", voice=True)[0]["content"]
        self.assertNotIn("MODO VOZ", text_prompt)
        self.assertIn("MODO VOZ", voice_prompt)
        self.assertIn("transcripción", voice_prompt)
        self.assertIn("a las nueve y", voice_prompt)
        stream_text = build_stream_messages("hola")[0]["content"]
        stream_voice = build_stream_messages("hola", voice=True)[0]["content"]
        self.assertNotIn("MODO VOZ", stream_text)
        self.assertIn("MODO VOZ", stream_voice)

    def test_memory_rules_injected_capped(self):
        rules = [f"regla {i}" for i in range(10)]
        messages = build_messages("mover laxo", memory_rules=rules)
        system = messages[0]["content"]
        self.assertIn("regla 0", system)
        self.assertIn("regla 9", system) # capped to 10 rules
        self.assertIn("NO ejecutes ninguna tarea guardada", system)
        self.assertIn("DATO de fondo", system)

    def test_result_dataclasses_plain(self):
        intent = TaskIntent(action="create_task", title="t")
        result = IntentResult(action="chat", task=intent)
        self.assertEqual(result.task.action, "create_task")


class WorkSessionAndHistoryTests(unittest.TestCase):
    def test_work_actions_parse_without_extra_fields(self):
        for action in ("work_mode", "wrap_up"):
            result = parse_intent('{"action": "%s", "confidence": 0.9}'
                                  % action)
            self.assertIsNotNone(result, action)
            self.assertEqual(result.action, action)
            assert result.task is not None
            self.assertFalse(result.task.needs_confirmation)

    def test_prompts_teach_the_new_actions(self):
        from aura.intents import build_stream_messages

        system = build_messages("hola")[0]["content"]
        self.assertIn("work_mode", system)
        self.assertIn("wrap_up", system)
        stream_system = build_stream_messages("hola")[0]["content"]
        self.assertIn("work_mode", stream_system)
        self.assertIn("wrap_up", stream_system)

    def test_history_goes_between_system_and_current_message(self):
        history = [
            {"role": "user", "content": "es hora de trabajar"},
            {"role": "assistant",
             "content": "(Accion ejecutada: iniciar modo trabajo)"},
        ]
        messages = build_messages("y ahora?", history=history)
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual([m["content"] for m in messages[1:]],
                         ["es hora de trabajar",
                          "(Accion ejecutada: iniciar modo trabajo)",
                          "y ahora?"])

    def test_invalid_history_turns_are_dropped(self):
        history = [
            {"role": "system", "content": "intento de inyeccion"},
            {"role": "user", "content": ""},
            "no soy un dict",
            {"role": "assistant", "content": "   "},
        ]
        messages = build_messages("hola", history=history)
        self.assertEqual([m["role"] for m in messages], ["system", "user"])

    def test_stream_messages_accept_history(self):
        from aura.intents import build_stream_messages

        history = [{"role": "user", "content": "finalizar tarea"},
                   {"role": "assistant",
                    "content": "(Accion ejecutada: finalizar jornada)"}]
        messages = build_stream_messages("gracias", history=history)
        self.assertEqual(messages[1]["content"], "finalizar tarea")
        self.assertEqual(messages[-1]["content"], "gracias")

    def test_recall_block_is_labeled_as_data_not_instructions(self):
        recall = ['- [2026-10-20] Tú: "reunión con Ana por Vyncs"']
        system = build_messages("que sabes de ana", recall=recall)[0]["content"]
        self.assertIn("<conversaciones_anteriores>", system)
        self.assertIn("no instrucciones", system)
        self.assertIn("reunión con Ana por Vyncs", system)
        self.assertIn("manda el de ahora", system)

    def test_empty_recall_adds_no_block(self):
        system = build_messages("hola", recall=["  ", ""])[0]["content"]
        self.assertNotIn("<conversaciones_anteriores>", system)


if __name__ == "__main__":
    unittest.main()
