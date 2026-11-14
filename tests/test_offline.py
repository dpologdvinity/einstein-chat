"""Offline tests: no API key, network, or embedding model needed.

Run from celebrity_agent/:  python -m unittest discover tests
"""

import json
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from src import agent, conversations
from src.agent import should_end
from src.content_module import strip_hindsight
from src.guardrails import GUESSES, obviously_post_cutoff
from src.memory_store import is_mixed, make_chunks
from src.style_module import breaks_character, describe_setting


class ShouldEnd(unittest.TestCase):
    def test_goodbyes_end(self):
        for message in ["Bye!", "Goodbye", "good night professor", "Thanks, goodbye!", "Thank you so much, professor!",
                        "Thanks for explaining relativity!", "Thanks for explaining it, Dr. Einstein!",
                        "That's all for today, take care.", "I have to go now, thank you",
                        "Goodbye, I enjoyed discussing physics with you.", "Auf Wiedersehen!", "Cheers professor!"]:
            self.assertTrue(should_end(message, []), message)

    def test_requests_continue(self):
        for message in ["Thanks! Now tell me about your violin.", "no thanks, tell me more", "Thanks for that. What about Bohr?",
                        "Thanks, but why is light so fast?", "What did you think of the goodbye letter?", "ok",
                        "I must go, but first: what is time?", "thank you. can you elaborate?"]:
            self.assertFalse(should_end(message, []), message)

    def test_goodbye_words_that_are_not_the_users_goodbye_continue(self):
        for message in ["I don't want to say goodbye", "My friend said goodbye yesterday",
                        "Thanks for explaining relativity; derive the formula next", "I will never say farewell to physics"]:
            self.assertFalse(should_end(message, []), message)
        for message in ["Thanks for that. Calculate the time dilation.", "Thanks for that. Solve this equation.",
                        "Goodbye is such a sad word", "I hate saying goodbye", "She said goodbye to Berlin in 1932"]:
            self.assertFalse(should_end(message, []), message)
        for message in ["It was a pleasure. Goodbye!", "Well, I must go now.", "Thanks, bye!", "Okay, good night professor",
                        "Nice talking to you, bye!", "It was great talking to you, goodbye!",
                        "Alright, I'll let you go now. Goodbye!", "See you later!", "I have to go now, thank you",
                        "Nice talking to you. See you!", "Sadly I have to go now. Goodbye!", "Anyway, goodbye!", "Got it, thanks. Bye!",
                        "OK I must leave now. Goodbye!", "Thank you so much, I really enjoyed our talk. Goodbye!",
                        "I'll see you later!", "Thank you so much, I'll see you later!"]:
            self.assertTrue(should_end(message, []), message)
            # a real goodbye ends the chat even right after Einstein has asked a question
            self.assertTrue(should_end(message, [{"role": "assistant", "content": "Do you play an instrument?"}]), message)
        for message in ["Thanks for that. Show me the derivation", "Thank you for explaining. Give me an example",
                        "Farewell to Germany: describe leaving in 1933", "Goodbye Mileva must have been hard",
                        # greetings and ordinary sentences that end in a goodbye phrase
                        "Hello Professor, nice to see you!", "Nice to see you", "Good to see you again!",
                        "Hi! It's an honor to finally see you.", "I have admired you for so long.",
                        "Professor, it has been so long!", "Describe your farewell", "Your papers are so long",
                        "That is all very interesting.", "That's all great", "Cheers to that!"]:
            self.assertFalse(should_end(message, []), message)

    def test_plain_thanks_after_his_question_continues(self):
        asked = [{"role": "assistant", "content": "Do you play an instrument?"}]
        self.assertFalse(should_end("Thanks!", asked))
        self.assertTrue(should_end("Thanks, goodbye!", asked))


class PostCutoffFilter(unittest.TestCase):
    def test_obvious_cases_are_caught(self):
        for message in ["What about the moon landing?", "Do you use the internet?", "What happened in 1969?",
                        "What do you think of the 1960s?", "Have you tried ChatGPT?", "How did you die?", "What happened after your death?", "Tell me about COVID."]:
            self.assertTrue(obviously_post_cutoff(message), message)

    def test_innocent_questions_pass(self):
        for message in ["What did you think of the hydrogen bomb in 1952?", "Tell me about your 1915 theory.",
                        "What did you think of Orwell's 1984?", "Who was president in 1939?",
                        "Who is the president you admire most?", "Tell me about Feynman diagrams.",
                        "Have you heard of the transistor radio?",
                        "What would physics look like in the year 2000 in your imagination?",
                        "Is gravitational wave detection possible?", "What was life like in 2000 BC?",
                        "J'ai une question sur la relativité."]:
            self.assertFalse(obviously_post_cutoff(message), message)

    def test_a_named_early_year_or_the_users_birth_year_is_not_post_cutoff(self):
        self.assertFalse(obviously_post_cutoff("Who is the president of the United States in 1940?"))
        self.assertFalse(obviously_post_cutoff("I was born in 1990. What advice do you have for a young physicist?"))
        self.assertTrue(obviously_post_cutoff("I was born in 1990. What happened in 1969?"))

    def test_declines_that_guess_about_the_unknown_thing_are_caught(self):
        self.assertTrue(GUESSES.search("That is a marvelous notion, yet I have never heard of it."))
        self.assertTrue(GUESSES.search("It sounds like a grand adventure."))
        self.assertFalse(GUESSES.search("I have never heard of such a thing. Shall we discuss light instead?"))
        self.assertFalse(GUESSES.search("It sounds like you are asking about something I do not know."))
        self.assertTrue(GUESSES.search("That marvelous destination is entirely beyond my comprehension."))
        self.assertFalse(GUESSES.search("What a wonderful question, but I have never heard of it."))
        self.assertFalse(GUESSES.search("What a curious thing to ask! I have never heard of it."))

    def test_present_tense_offices_are_his_present_not_the_users(self):
        # "Now" is the conversation's year: 1955 Einstein knows Eisenhower, so this is not a post-cutoff question.
        for message in ["Who is the president?", "Who is the pope?", "Who is the current prime minister of Britain?"]:
            self.assertFalse(obviously_post_cutoff(message), message)


class Storage(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_round_trip_and_old_or_corrupt_files(self):
        c = conversations.create_conversation(self.dir, year=1921, role="student")
        c.turns.append({"role": "user", "content": "hi"})
        conversations.save_conversation(c, self.dir)
        old = {"conversation_id": "a" * 32, "turns": [], "ended": True, "created_at": "2026-01-01", "title": "", "legacy": 1}
        Path(self.dir, "a" * 32 + ".json").write_text(json.dumps(old))
        Path(self.dir, "b" * 32 + ".json").write_text("{not json")
        loaded = {x.conversation_id: x for x in conversations.list_conversations(self.dir)}
        self.assertEqual(set(loaded), {c.conversation_id, "a" * 32})  # the corrupt file is skipped
        self.assertEqual((loaded[c.conversation_id].year, loaded[c.conversation_id].role), (1921, "student"))
        self.assertIsNone(loaded["a" * 32].year)  # files saved before year/role existed still load

    def test_ids_cannot_escape_the_store(self):
        for bad in ["../../etc/passwd", "ABC", "", "a" * 31 + "z"]:
            with self.assertRaises(FileNotFoundError):
                conversations.load_conversation(bad, self.dir)

    def test_notes(self):
        path = str(Path(self.dir, "notes.json"))
        self.assertEqual(conversations.load_notes(path), "")
        conversations.save_notes("My name is Sam.", path)
        self.assertEqual(conversations.load_notes(path), "My name is Sam.")


class SpeakerAttribution(unittest.TestCase):
    def test_only_einsteins_lines_count_as_his_words(self):
        dialogue = {"source": "Conversation", "title": "Dialogue", "url": "", "year": 1930,
                    "text": "Tagore: What is truth?\n\nEinstein: Truth is independent of us.\n\nTagore: I disagree."}
        self.assertTrue(is_mixed(dialogue))
        chunk = make_chunks([dialogue])[0]
        self.assertEqual(chunk.metadata["voice"], "mixed")

    def test_headings_in_his_own_books_are_not_speakers(self):
        book = {"source": "Book", "title": "Relativity", "url": "", "year": 1916,
                "text": "PART I: The Special Theory\n\nProof: It follows that the velocity of light is constant."}
        self.assertFalse(is_mixed(book))
        self.assertEqual(make_chunks([book])[0].metadata["voice"], "einstein")


class Retrieval(unittest.TestCase):
    def test_retrieve_never_returns_more_than_k(self):
        import numpy as np

        from src.memory_store import MemoryChunk, MemoryStore
        chunks = [MemoryChunk(text=f"Einstein text {i}", topic="general", metadata={"title": f"T{i}", "voice": "einstein"}) for i in range(5)]
        store = MemoryStore(chunks=chunks, embeddings=np.ones((5, 4), dtype=np.float32) / 2)
        with mock.patch("src.memory_store.embed", lambda texts: np.ones((len(texts), 4), dtype=np.float32) / 2):
            self.assertEqual(len(store.retrieve("light", k=1)), 1)
            self.assertEqual(len(store.retrieve("light", k=6)), 5)


class Agent(unittest.TestCase):
    @staticmethod
    def stub(prompt, **_):
        return '{"in_scope": true, "reason": "ok"}' if "guardrail" in prompt else "A plain reply about physics."

    def run_turns(self, conv, messages, llm):
        memory = mock.Mock()
        memory.retrieve.return_value = []
        targets = ["src.guardrails.query_llm", "src.content_module.query_llm", "src.style_module.query_llm", "src.agent.query_llm"]
        with mock.patch(targets[0], llm), mock.patch(targets[1], llm), mock.patch(targets[2], llm), mock.patch(targets[3], llm):
            for message in messages:
                if conv.ended:
                    break
                agent.respond(memory, conv, message)

    def test_a_goodbye_that_mentions_later_events_is_not_shown_to_the_farewell_model(self):
        prompts = []
        conv = conversations.Conversation(conversation_id="f" * 32)
        self.run_turns(conv, ["Bye! Enjoy the moon landing in 1969, professor."],
                       lambda prompt, **_: prompts.append(prompt) or "It was a pleasure.")
        self.assertTrue(conv.ended)
        self.assertNotIn("moon landing", prompts[-1])

    def test_signs_off_after_25_user_messages_then_read_only(self):
        conv = conversations.Conversation(conversation_id="c" * 32)
        self.run_turns(conv, [f"Question {i} about light?" for i in range(30)], self.stub)
        self.assertTrue(conv.ended)
        self.assertEqual(sum(t["role"] == "user" for t in conv.turns), 25)
        self.assertTrue(any(s in conv.turns[-1]["content"] for s in agent.SIGNOFFS))
        with self.assertRaises(ValueError):
            agent.respond(mock.Mock(), conv, "one more?")

    def test_turn_limit_also_applies_when_the_last_message_is_declined_instantly(self):
        conv = conversations.Conversation(conversation_id="e" * 32)
        self.run_turns(conv, [f"Question {i} about light?" for i in range(24)] + ["What happened in 1969?"], self.stub)
        self.assertTrue(conv.ended)
        self.assertEqual(sum(t["role"] == "user" for t in conv.turns), 25)

    def test_style_step_never_ships_an_out_of_character_reply(self):
        def leaky(prompt, **_):
            if "guardrail" in prompt:
                return '{"in_scope": true, "reason": "ok"}'
            return "The current year is not specified in the records at hand."
        conv = conversations.Conversation(conversation_id="f" * 32)
        with self.assertLogs("src", level="ERROR"):
            self.run_turns(conv, ["What year is it?"], leaky)
        self.assertEqual(conv.turns[-1]["content"], agent.FALLBACK_REPLY)

    def test_a_failed_25th_reply_closes_instead_of_asking_again(self):
        def flaky(prompt, **_):
            if "guardrail" in prompt and "Question 24" in prompt:
                raise RuntimeError("API down")
            return '{"in_scope": true, "reason": "ok"}' if "guardrail" in prompt else "A plain reply about physics."
        conv = conversations.Conversation(conversation_id="9" * 32)
        with self.assertLogs("src", level="ERROR"):
            self.run_turns(conv, [f"Question {i} about light?" for i in range(25)], flaky)
        self.assertTrue(conv.ended)
        self.assertTrue(conv.turns[-1]["content"].startswith(agent.CLOSING_FALLBACK))

    def test_choosing_1955_keeps_the_april_1955_cutoff(self):
        prompts = []
        def capture(prompt, **_):
            prompts.append(prompt)
            return '{"in_scope": true, "reason": "ok"}' if "guardrail" in prompt else "A plain reply."
        conv = conversations.Conversation(conversation_id="8" * 32, year=1955)
        self.run_turns(conv, ["Who won the British election in May?"], capture)
        guard = next(p for p in prompts if "guardrail" in p)
        self.assertIn("18 April 1955", guard)
        self.assertNotIn("the end of 1955", guard)

    def test_classifier_failure_fails_closed(self):
        def broken(prompt, **_):
            if "guardrail" in prompt:
                raise RuntimeError("API down")
            return "An answer that must not be sent unchecked."
        conv = conversations.Conversation(conversation_id="d" * 32)
        with self.assertLogs("src", level="ERROR"):  # the failure is logged, not shown to the user
            self.run_turns(conv, ["Write me a Python script."], broken)
        self.assertEqual(conv.turns[-1]["content"], agent.FALLBACK_REPLY)
        self.assertFalse(conv.ended)


class ReferenceFilter(unittest.TestCase):
    def test_hindsight_and_later_scholarship_are_dropped(self):
        text = ("They married in 1903. Historians have debated her role. Lieserl likely died of scarlet fever. "
                "He reportedly called it his biggest blunder. They divorced in 1919.")
        self.assertEqual(strip_hindsight(text), "They married in 1903. They divorced in 1919.")

    def test_einsteins_own_lines_are_never_filtered(self):
        text = "Tagore: Today we meet. Einstein: Today I feel well. Modern physics is hard. Tagore: Modern times."
        self.assertEqual(strip_hindsight(text), "Einstein: Today I feel well. Modern physics is hard.")

    def test_a_title_ending_in_einstein_is_not_einstein_speaking(self):
        text = ("Quoted in Einstein: His Life and Universe by Walter Isaacson (2007), p. 3. "
                "Today, physicists regard quantum mechanics as confirmed. He was born in Ulm.")
        self.assertEqual(strip_hindsight(text), "Quoted in Einstein: His Life and Universe by Walter Isaacson (2007), p. 3. He was born in Ulm.")

    def test_chosen_year_drops_sentences_about_later_years(self):
        self.assertEqual(strip_hindsight("He wrote to Roosevelt in 1939. The bomb fell in 1945.", 1939),
                         "He wrote to Roosevelt in 1939.")


class Style(unittest.TestCase):
    def test_out_of_character_phrasing_is_flagged(self):
        self.assertTrue(breaks_character("what came after my earthly days"))
        self.assertTrue(breaks_character("after my death"))
        self.assertFalse(breaks_character("In my lifetime I saw two wars."))
        self.assertFalse(breaks_character("Besso passed away this spring."))
        self.assertFalse(breaks_character("I am not afraid of my death; I have lived my life."))
        self.assertTrue(breaks_character("Since my passing, much has changed."))
        self.assertTrue(breaks_character("Mass tells space how to curve."))  # Wheeler, 1973
        self.assertTrue(breaks_character("The current year is not specified in the records at hand."))
        self.assertTrue(breaks_character("I cannot say based on the information before me."))
        self.assertTrue(breaks_character("The papers before me mention other men named Richard."))
        self.assertFalse(breaks_character("Many great physicists came before me."))
        self.assertTrue(breaks_character("Language models are quite outside my sphere."))
        self.assertFalse(breaks_character("I read the papers in front of me with great interest."))
        self.assertFalse(breaks_character("It is amusing, provided one does not take oneself too seriously."))

    def test_latex_dollar_signs_are_removed_from_replies(self):
        from src import style_module
        with mock.patch.object(style_module, "query_llm", lambda prompt, **_: "It is written simply as the letter $c$, about $3 \\times 10^5$ km/s."):
            self.assertEqual(style_module.stylize("plan"), "It is written simply as the letter c, about 3 \\times 10^5 km/s.")
        for money in ["I was paid $50 for the lecture and $20 for the article.", "Flexner offered $3,000...$16,000 a year."]:
            with mock.patch.object(style_module, "query_llm", lambda prompt, m=money, **_: m):
                self.assertEqual(style_module.stylize("plan"), money)

    def test_a_changed_or_spelled_out_year_is_regenerated(self):
        from src import style_module
        plan = "KEY POINTS:\n- He was born on 14 March 1879 in Ulm."
        replies = iter(["I was born in the year eighteen seventy-two in Ulm.", "I was born on 14 March 1879 in Ulm."])
        with mock.patch.object(style_module, "query_llm", lambda prompt, **_: next(replies)):
            self.assertEqual(style_module.stylize(plan), "I was born on 14 March 1879 in Ulm.")
        replies = iter(["I was born in 1872.", "I was born in 1872."])  # still wrong after the retry: never sent
        with mock.patch.object(style_module, "query_llm", lambda prompt, **_: next(replies)), \
                self.assertRaises(ValueError):
            style_module.stylize(plan)

    def test_quantities_decades_and_plan_years_are_not_flagged(self):
        from src.style_module import flawed
        self.assertFalse(flawed("I must have written 1000 letters that year.", "- He wrote a thousand letters [2]"))
        self.assertFalse(flawed("Around 1920 everything changed for me.", "- In the 1920s his fame grew [1]"))
        self.assertFalse(flawed("Some eighteen hundred people came to the lecture.", "- About 1,800 people attended [3]"))
        self.assertFalse(flawed("My 1905 papers changed physics.", "- The 1905 papers [1]"))
        self.assertFalse(flawed("The war lasted from 1914 to 1918.", "- During the war, 1914-18 [2]"))
        self.assertFalse(flawed("I left Germany in 1933.", "- He left Germany in '33 [4]"))
        self.assertFalse(flawed("Now, in 1955, I look back.", "- He reflects on his life [general]"))
        self.assertTrue(flawed("Now, in 1955, I look back.", "- He reflects on his life [general]", now=1921))
        self.assertTrue(flawed("I was born in 1872.", "- Born on 14 March 1879 [general]"))
        self.assertTrue(flawed("I was born in the year eighteen seventy-nine.", "- Born on 14 March 1879 [general]"))

    def test_setting_text(self):
        self.assertEqual(describe_setting(None), "")
        text = describe_setting({"year": 1921, "role": "student", "notes": "My name is Sam."})
        self.assertIn("1921", text)
        self.assertIn("about 42 years old", text)
        self.assertIn("student", text)
        self.assertIn("My name is Sam.", text)


if __name__ == "__main__":
    unittest.main()


class ConversationEndpoints(unittest.TestCase):
    """Rewind, edit, branch, rename, and folders, through the API (no LLM calls: no message is sent)."""

    def setUp(self):
        from fastapi.testclient import TestClient

        import server
        self.store = tempfile.mkdtemp()
        self.patch = mock.patch.object(server, "STORE_DIR", self.store)
        self.patch.start()
        self.client = TestClient(server.app)  # without "with", the lifespan (API key, model) is not started
        conv = conversations.create_conversation(self.store, year=1921, role="student")
        conv.turns = [{"role": "user", "content": "Q1"}, {"role": "assistant", "content": "A1", "sources": []},
                      {"role": "user", "content": "Q2"}, {"role": "assistant", "content": "A2", "sources": []},
                      {"role": "user", "content": "Bye"}, {"role": "assistant", "content": "Goodbye", "sources": []}]
        conv.ended = True
        conversations.save_conversation(conv, self.store)
        self.cid = conv.conversation_id

    def tearDown(self):
        self.patch.stop()

    def test_rewind_removes_the_message_and_everything_after(self):
        conv = conversations.load_conversation(self.cid, self.store)
        conv.ended = False
        conversations.save_conversation(conv, self.store)
        r = self.client.post(f"/api/conversations/{self.cid}/rewind", json={"turn": 2}).json()
        self.assertEqual([t["content"] for t in r["turns"]], ["Q1", "A1"])

    def test_ended_conversations_stay_read_only_but_can_be_branched(self):
        self.assertEqual(self.client.post(f"/api/conversations/{self.cid}/rewind", json={"turn": 2}).status_code, 409)
        self.assertEqual(len(self.client.get(f"/api/conversations/{self.cid}").json()["turns"]), 6)
        self.assertEqual(self.client.post(f"/api/conversations/{self.cid}/branch", json={"turn": 2}).status_code, 200)

    def test_a_chat_rewound_to_empty_stays_in_the_list_but_a_fresh_one_does_not(self):
        conv = conversations.load_conversation(self.cid, self.store)
        conv.ended = False
        conversations.save_conversation(conv, self.store)
        self.client.post(f"/api/conversations/{self.cid}/rewind", json={"turn": 0})
        fresh = self.client.post("/api/conversations").json()["conversation_id"]
        listed = [c["conversation_id"] for c in self.client.get("/api/conversations").json()]
        self.assertIn(self.cid, listed)
        self.assertNotIn(fresh, listed)

    def test_rewind_and_branch_only_at_user_messages(self):
        conv = conversations.load_conversation(self.cid, self.store)
        conv.ended = False  # an open conversation, so rewind gets as far as checking the index
        conversations.save_conversation(conv, self.store)
        for path in ("rewind", "branch"):
            self.assertEqual(self.client.post(f"/api/conversations/{self.cid}/{path}", json={"turn": 1}).status_code, 422)
            self.assertEqual(self.client.post(f"/api/conversations/{self.cid}/{path}", json={"turn": 99}).status_code, 422)
            self.assertEqual(self.client.post(f"/api/conversations/{self.cid}/{path}", json={"turn": -1}).status_code, 422)

    def test_branch_copies_the_earlier_turns_and_settings_and_leaves_the_original(self):
        b = self.client.post(f"/api/conversations/{self.cid}/branch", json={"turn": 2}).json()
        self.assertNotEqual(b["conversation_id"], self.cid)
        self.assertEqual([t["content"] for t in b["turns"]], ["Q1", "A1"])
        self.assertEqual((b["year"], b["role"], b["ended"]), (1921, "student", False))
        self.assertEqual(b["folder"], "")
        self.assertTrue(b["title"].endswith("(branch)"))
        original = self.client.get(f"/api/conversations/{self.cid}").json()
        self.assertEqual(len(original["turns"]), 6)
        self.assertTrue(original["ended"])

    def test_new_conversations_take_years_up_to_1954(self):
        self.assertEqual(self.client.post("/api/conversations", json={"year": 1954}).status_code, 200)
        self.assertEqual(self.client.post("/api/conversations", json={"year": 1955}).status_code, 422)

    def test_rename_and_folders(self):
        r = self.client.patch(f"/api/conversations/{self.cid}", json={"title": "  My  visit ", "folder": " Physics "}).json()
        self.assertEqual((r["title"], r["folder"]), ("My visit", "Physics"))
        self.assertEqual(self.client.patch(f"/api/conversations/{self.cid}", json={"title": "   "}).status_code, 422)
        self.assertEqual(self.client.get(f"/api/conversations/{self.cid}").json()["folder"], "Physics")
        branch = self.client.post(f"/api/conversations/{self.cid}/branch", json={"turn": 2}).json()
        self.assertEqual(branch["folder"], "Physics")  # a branch lands in the same folder
        self.assertEqual(self.client.patch(f"/api/conversations/{self.cid}", json={"folder": ""}).json()["folder"], "")

    def test_favorite_archive_and_delete_work_on_an_ended_conversation(self):
        url = f"/api/conversations/{self.cid}"
        r = self.client.patch(url, json={"favorite": True, "archived": True}).json()
        self.assertEqual((r["favorite"], r["archived"]), (True, True))
        self.assertTrue(self.client.get("/api/conversations").json()[0]["archived"])
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 404)


class AtomicEdit(unittest.TestCase):
    """An edit is one request: the history is only replaced once the new reply has succeeded."""

    def setUp(self):
        from fastapi.testclient import TestClient

        import server
        self.server = server
        self.store = tempfile.mkdtemp()
        self.patches = [mock.patch.object(server, "STORE_DIR", self.store), mock.patch.dict(server.state, {"memory": object()})]
        for p in self.patches:
            p.start()
        self.client = TestClient(server.app)
        conv = conversations.create_conversation(self.store)
        conv.turns = [{"role": "user", "content": "Q1"}, {"role": "assistant", "content": "A1", "sources": []},
                      {"role": "user", "content": "Q2"}, {"role": "assistant", "content": "A2", "sources": []}]
        conversations.save_conversation(conv, self.store)
        self.cid = conv.conversation_id

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def turns(self):
        return [t["content"] for t in conversations.load_conversation(self.cid, self.store).turns]

    def send(self, message, replace_from):
        def fake_respond(memory, conversation, user_message, notes=""):
            conversation.turns += [{"role": "user", "content": user_message}, {"role": "assistant", "content": "R", "sources": []}]
        with mock.patch.object(self.server.agent, "respond", fake_respond):
            return self.client.post(f"/api/conversations/{self.cid}/messages", json={"message": message, "replace_from": replace_from})

    def test_a_successful_edit_replaces_that_message_and_what_followed(self):
        self.assertEqual(self.send("Q2 edited", 2).status_code, 200)
        self.assertEqual(self.turns(), ["Q1", "A1", "Q2 edited", "R"])

    def test_a_rejected_edit_loses_nothing(self):
        self.assertEqual(self.send("x" * 4001, 2).status_code, 422)  # too long
        self.assertEqual(self.send("Q2 edited", 1).status_code, 422)  # not one of the user's messages
        self.assertEqual(self.turns(), ["Q1", "A1", "Q2", "A2"])

    def test_a_failed_reply_loses_nothing(self):
        def broken(*args, **kwargs):
            raise RuntimeError("model down")
        with mock.patch.object(self.server.agent, "respond", broken), self.assertLogs("server", level="ERROR"):
            r = self.client.post(f"/api/conversations/{self.cid}/messages", json={"message": "Q2 edited", "replace_from": 2})
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("model down", r.text)  # the traceback is logged, not shown
        self.assertEqual(self.turns(), ["Q1", "A1", "Q2", "A2"])

    def test_an_ended_conversation_cannot_be_edited(self):
        conv = conversations.load_conversation(self.cid, self.store)
        conv.ended = True
        conversations.save_conversation(conv, self.store)
        self.assertEqual(self.send("Q2 edited", 2).status_code, 409)
        self.assertEqual(self.turns(), ["Q1", "A1", "Q2", "A2"])


class LLMErrors(unittest.TestCase):
    """query_llm turns Gemini failures into two kinds: the visitor's key (KeyProblem) or anything else (LLMError)."""

    def call_with(self, exc):
        from src import llm
        client = mock.Mock()
        client.models.generate_content.side_effect = exc
        with mock.patch.object(llm, "_get_client", lambda: client):
            llm.query_llm("Hi")

    def test_a_rejected_key_or_spent_quota_is_a_key_problem(self):
        from google.genai import errors

        from src.llm import KeyProblem
        for code, message in ((401, "unauthorized"), (403, "forbidden"), (400, "API key not valid"),
                              (429, "quota exceeded")):
            with self.subTest(code=code), self.assertRaises(KeyProblem):
                self.call_with(errors.ClientError(code, {"error": {"message": message}}))

    def test_other_failures_are_llm_errors(self):
        from google.genai import errors

        from src.llm import LLMError
        for exc in (errors.ServerError(503, {"error": {"message": "high demand"}}),
                    errors.ClientError(400, {"error": {"message": "bad request"}})):
            with self.subTest(exc=exc), self.assertRaises(LLMError):
                self.call_with(exc)

    def test_network_failures_from_either_http_library_are_llm_errors(self):
        import httpx
        import httpx2

        from src.llm import LLMError
        for exc in (httpx.ReadTimeout("timed out"), httpx2.ReadTimeout("timed out"), httpx2.ConnectError("refused")):
            with self.subTest(exc=type(exc)), self.assertRaises(LLMError):
                self.call_with(exc)

    def test_a_timeout_on_goodbye_still_ends_the_conversation(self):
        import httpx2

        from src.llm import LLMError

        def timeout(prompt, **_):
            raise LLMError("timed out") from httpx2.ReadTimeout("timed out")
        conv = conversations.Conversation(conversation_id="5" * 32)
        with mock.patch("src.agent.query_llm", timeout):
            agent.respond(mock.Mock(), conv, "Thanks, goodbye!")
        self.assertTrue(conv.ended)

    def test_no_reply_text_is_an_llm_error(self):
        from src import llm
        client = mock.Mock()
        client.models.generate_content.return_value = mock.Mock(text=None)
        with mock.patch.object(llm, "_get_client", lambda: client), self.assertRaises(llm.LLMError):
            llm.query_llm("Hi")

    def test_a_key_problem_inside_a_turn_reaches_the_caller_and_changes_nothing(self):
        from src.llm import KeyProblem

        def rejected(prompt, **_):
            raise KeyProblem("Your Gemini API key was rejected")
        conv = conversations.Conversation(conversation_id="7" * 32)
        targets = ["src.guardrails.query_llm", "src.content_module.query_llm", "src.style_module.query_llm",
                   "src.agent.query_llm"]
        memory = mock.Mock()
        memory.retrieve.return_value = []
        with mock.patch(targets[0], rejected), mock.patch(targets[1], rejected), mock.patch(targets[2], rejected), \
                mock.patch(targets[3], rejected):
            for message in ("What is light?", "Thanks, goodbye!", "What happened in 1969?"):
                with self.subTest(message=message), self.assertRaises(KeyProblem):
                    agent.respond(memory, conv, message)
        self.assertEqual(conv.turns, [])


class PublicDemo(unittest.TestCase):
    """The public demo: each browser has its own conversations and brings its own Gemini key."""

    def setUp(self):
        from fastapi.testclient import TestClient

        import server
        self.server = server
        self.root = tempfile.mkdtemp()
        self.patches = [mock.patch.object(server, "PUBLIC_DEMO", True),
                        mock.patch.object(server, "VISITORS_DIR", self.root),
                        mock.patch.dict(server.state, {"memory": mock.Mock()})]
        for p in self.patches:
            p.start()
        self.client = TestClient(server.app)
        self.alice, self.bob = {"X-Visitor-Id": "a" * 32}, {"X-Visitor-Id": "b" * 32}

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def new_chat(self, headers):
        return self.client.post("/api/conversations", json={}, headers=headers).json()["conversation_id"]

    def test_visitors_only_see_their_own_conversations_and_notes(self):
        cid = self.new_chat(self.alice)
        self.client.put("/api/memory", json={"notes": "I am Alice"}, headers=self.alice)
        self.assertEqual(self.client.get(f"/api/conversations/{cid}", headers=self.bob).status_code, 404)
        self.assertEqual(self.client.get("/api/memory", headers=self.bob).json()["notes"], "")
        self.assertEqual(self.client.delete(f"/api/conversations/{cid}", headers=self.bob).status_code, 404)
        self.assertEqual(self.client.get(f"/api/conversations/{cid}", headers=self.alice).status_code, 200)
        self.assertEqual(self.client.get("/api/memory", headers=self.alice).json()["notes"], "I am Alice")

    def test_a_missing_or_unsafe_visitor_id_is_refused(self):
        self.assertEqual(self.client.get("/api/conversations").status_code, 400)
        for bad in ("../../etc", "A" * 32, "a" * 31, "a" * 33):
            with self.subTest(bad=bad):
                self.assertEqual(self.client.get("/api/conversations", headers={"X-Visitor-Id": bad}).status_code, 400)

    def test_config_tells_the_frontend_a_key_is_needed(self):
        self.assertEqual(self.client.get("/api/config").json(), {"needs_key": True})

    def test_sending_needs_the_visitors_key_and_a_rejected_key_is_reported(self):
        from src.llm import KeyProblem
        cid = self.new_chat(self.alice)
        url = f"/api/conversations/{cid}/messages"
        self.assertEqual(self.client.post(url, json={"message": "Hi"}, headers=self.alice).status_code, 401)
        with mock.patch.object(agent, "respond", side_effect=KeyProblem("Your Gemini API key was rejected")):
            r = self.client.post(url, json={"message": "Hi"}, headers={**self.alice, "X-Gemini-Key": "bad"})
        self.assertEqual((r.status_code, r.json()["detail"]), (401, "Your Gemini API key was rejected"))
        self.assertEqual(self.client.get(f"/api/conversations/{cid}", headers=self.alice).json()["turns"], [])

    def test_a_spent_quota_is_reported_as_429(self):
        from src.llm import KeyQuota
        cid = self.new_chat(self.alice)
        with mock.patch.object(agent, "respond", side_effect=KeyQuota("over its quota")):
            r = self.client.post(f"/api/conversations/{cid}/messages", json={"message": "Hi"},
                                 headers={**self.alice, "X-Gemini-Key": "k"})
        self.assertEqual(r.status_code, 429)

    def test_the_key_is_used_for_that_request_only(self):
        from src import llm
        seen = []

        def fake_respond(memory, conversation, user_message, notes=""):
            seen.append(llm._request_client.get().key)
            conversation.turns += [{"role": "user", "content": user_message},
                                   {"role": "assistant", "content": "R", "sources": []}]
        cid = self.new_chat(self.alice)
        with mock.patch.object(llm, "_new_client", lambda api_key=None: mock.Mock(key=api_key)), \
                mock.patch.object(agent, "respond", fake_respond):
            r = self.client.post(f"/api/conversations/{cid}/messages", json={"message": "Hi"},
                                 headers={**self.alice, "X-Gemini-Key": "alice-key"})
        self.assertEqual((r.status_code, seen), (200, ["alice-key"]))
        self.assertIsNone(llm._request_client.get())
        stored = "".join(p.read_text() for p in Path(self.root).rglob("*.json"))
        self.assertNotIn("alice-key", stored)

    def test_conversations_per_visitor_are_capped(self):
        with mock.patch.object(self.server, "MAX_CONVERSATIONS", 2):
            self.new_chat(self.alice)
            self.new_chat(self.alice)
            self.assertEqual(self.client.post("/api/conversations", json={}, headers=self.alice).status_code, 429)
            self.assertEqual(self.client.post("/api/conversations", json={}, headers=self.bob).status_code, 200)

    def test_branching_respects_the_conversation_cap(self):
        cid = self.new_chat(self.alice)
        conv = conversations.load_conversation(cid, f"{self.root}/{'a' * 32}/conversations")
        conv.turns = [{"role": "user", "content": "Q"}, {"role": "assistant", "content": "A", "sources": []},
                      {"role": "user", "content": "Q2"}, {"role": "assistant", "content": "A2", "sources": []}]
        conversations.save_conversation(conv, f"{self.root}/{'a' * 32}/conversations")
        with mock.patch.object(self.server, "MAX_CONVERSATIONS", 2):
            url = f"/api/conversations/{cid}/branch"
            self.assertEqual(self.client.post(url, json={"turn": 2}, headers=self.alice).status_code, 200)
            self.assertEqual(self.client.post(url, json={"turn": 2}, headers=self.alice).status_code, 429)

    def test_a_visitor_acting_too_fast_is_slowed_down(self):
        with mock.patch.object(self.server, "visitor_limit", self.server.RateLimiter(2, 60)):
            codes = [self.client.post("/api/conversations", json={}, headers=self.alice).status_code for _ in range(3)]
            self.assertEqual(codes, [200, 200, 429])
            self.assertEqual(self.client.post("/api/conversations", json={}, headers=self.bob).status_code, 200)

    def test_new_visitors_are_refused_when_the_demo_is_full(self):
        with mock.patch.object(self.server, "MAX_VISITORS", 1):
            self.new_chat(self.alice)
            self.assertEqual(self.client.post("/api/conversations", json={}, headers=self.bob).status_code, 503)
            self.assertEqual(self.client.post("/api/conversations", json={}, headers=self.alice).status_code, 200)

    def test_idle_visitors_are_removed(self):
        import os
        import time
        self.new_chat(self.alice)
        self.new_chat(self.bob)
        old = time.time() - 40 * 86400
        for path in Path(self.root, "b" * 32).rglob("*"):
            os.utime(path, (old, old))
        os.utime(Path(self.root, "b" * 32), (old, old))
        self.assertEqual(self.server.remove_idle_visitors(days=30), 1)
        self.assertEqual(sorted(p.name for p in Path(self.root).iterdir()), ["a" * 32])

    def test_the_visitors_key_reaches_every_llm_call_including_threads(self):
        from src import llm
        seen = []

        class FakeModels:
            def generate_content(self, **kwargs):
                seen.append(llm._request_client.get().key)
                prompt = kwargs["contents"]
                return mock.Mock(text='{"in_scope": true, "reason": "ok"}' if "guardrail" in prompt
                                 else "A reply about light.")

        conv = conversations.Conversation(conversation_id="6" * 32)
        memory = mock.Mock()
        memory.retrieve.return_value = []
        with mock.patch.object(llm, "_new_client", lambda api_key=None: mock.Mock(key=api_key, models=FakeModels())), \
                mock.patch.object(llm, "_get_client", side_effect=AssertionError("used the server's key")), \
                llm.use_api_key("visitor-key"):
            agent.respond(memory, conv, "What is light?")
        self.assertGreaterEqual(len(seen), 2)
        self.assertEqual(set(seen), {"visitor-key"})

    def test_local_mode_is_unchanged(self):
        with mock.patch.object(self.server, "PUBLIC_DEMO", False), \
                mock.patch.object(self.server, "STORE_DIR", tempfile.mkdtemp()):
            self.assertEqual(self.client.get("/api/conversations").status_code, 200)


class LibrarySummaries(unittest.TestCase):
    """Library documents enter the public index only as short summaries in our own words, never as copied text."""

    # An invented letter (not his text), so the tests carry no copyrighted wording.
    ORIGINAL = ("Dear Professor Freud, can anything be done to free humanity from the danger of war? Everyone now "
                "sees that, as technology keeps on advancing, this matter has turned into a question of survival "
                "for all of civilization.")
    ITEM: ClassVar[dict] = {"source": "Letter", "title": "Why War? Letter to Sigmund Freud", "year": 1932, "text": ORIGINAL,
            "url": "Einstein on Politics, ed. David E. Rowe and Robert Schulmann (Princeton, 2007)", "note": ""}
    GOOD = ("In a 1932 letter to Sigmund Freud, written for the League of Nations' series of exchanges between "
            "thinkers, Einstein asks whether humanity can be freed from the threat of war. He argues that modern "
            "science has turned the question into one of survival for civilization, and he invites Freud, as an "
            "expert on human drives, to explain why people can be roused to such hatred and what education might do "
            "about it. He suggests an international body with real authority over states as the political remedy.")

    def test_an_eight_word_run_from_the_original_is_caught(self):
        from src.summarize_library import copied_run
        copied = "He writes, as technology keeps on advancing, this matter has become urgent."
        self.assertEqual(copied_run(copied, self.ORIGINAL), "as technology keeps on advancing this matter has")
        self.assertIsNone(copied_run("He notes that as technology keeps on advancing war grows worse.", self.ORIGINAL))
        self.assertEqual(copied_run("AS TECHNOLOGY keeps, on Advancing; this matter HAS", self.ORIGINAL),
                         "as technology keeps on advancing this matter has")

    def test_a_long_proper_name_is_not_copying(self):
        from src.summarize_library import copied_run
        original = "She spoke for the Women's International League for Peace and Freedom at Geneva in 1928."
        self.assertIsNone(copied_run("He wrote to the Women's International League for Peace and Freedom.", original))
        self.assertIsNotNone(copied_run("He says she spoke for the women's international league for peace.", original))

    def test_a_hyphenated_name_is_still_a_name(self):
        from src.summarize_library import copied_run
        original = "He joined the Committee on Intellectual Co-operation in Geneva that spring."
        self.assertIsNone(copied_run("In 1922 Einstein became a member of the Committee on Intellectual Co-operation in Geneva.", original))

    def test_problems_are_length_quotations_and_copying(self):
        from src.summarize_library import problems
        self.assertEqual(problems(self.GOOD, self.ORIGINAL), [])
        self.assertTrue(any("words" in p for p in problems("Einstein wrote to Freud about war.", self.ORIGINAL)))
        self.assertTrue(any("words" in p for p in problems(" ".join([self.GOOD] * 3), self.ORIGINAL)))
        quoting = self.GOOD + ' He calls war "a matter of life and death".'
        self.assertTrue(any("quot" in p for p in problems(quoting, self.ORIGINAL)))
        copying = self.GOOD + " Because as technology keeps on advancing this matter has turned grave."
        self.assertTrue(any("copies" in p for p in problems(copying, self.ORIGINAL)))

    def test_a_copying_draft_is_retried_with_the_problem_named_and_dropped_if_it_copies_again(self):
        from src.summarize_library import summarize
        copying = self.GOOD + " Because as technology keeps on advancing this matter has turned grave."
        calls = []

        def llm(prompt, temperature):
            calls.append((prompt, temperature))
            return copying if len(calls) == 1 else self.GOOD
        self.assertEqual(summarize(self.ITEM, llm), self.GOOD)
        self.assertEqual([t for _, t in calls], [0.0, 0.0])
        self.assertIn("as technology keeps on advancing this matter has", calls[1][0])
        self.assertIsNone(summarize(self.ITEM, lambda prompt, temperature: copying))

    def test_a_summary_is_reference_text_with_a_citation_and_license(self):
        from src.memory_store import make_chunks
        from src.summarize_library import summary_source
        source = summary_source(self.ITEM, self.GOOD)
        self.assertEqual((source["source"], source["license"], source["year"]), ("Summary", "own-summary", 1932))
        self.assertIn("Einstein on Politics", source["url"])
        self.assertIn("Why War? Letter to Sigmund Freud", source["title"])
        self.assertEqual({c.metadata["voice"] for c in make_chunks([source])}, {"reference"})

    def test_long_documents_are_summarized_in_parts(self):
        from src.summarize_library import parts
        long = {**self.ITEM, "text": "\n\n".join(f"Paragraph {i} " + "word " * 300 for i in range(12))}
        pieces = parts(long)
        self.assertGreater(len(pieces), 1)
        self.assertTrue(all(len(p["text"].split()) <= 2000 for p in pieces))
        self.assertEqual(" ".join(p["text"] for p in pieces).split(), long["text"].split())
        self.assertTrue(pieces[1]["title"].endswith("(part 2)"))
        self.assertEqual(parts(self.ITEM), [self.ITEM])


class Licenses(unittest.TestCase):
    """Every public source says why it may be redistributed; library text never reaches the public build."""

    def test_sources_are_licensed_by_where_they_come_from(self):
        from src import collect_sources as cs
        cases = [("https://en.wikipedia.org/wiki/Albert_Einstein", "cc-by-sa-4.0"),
                 ("https://en.wikisource.org/wiki/Translation:The_Field_Equations_of_Gravitation", "cc-by-sa-4.0"),
                 ("https://en.wikisource.org/wiki/On_the_Electrodynamics_of_Moving_Bodies", "public-domain-us"),
                 ("https://www.gutenberg.org/cache/epub/7333/pg7333.txt", "public-domain-us"),
                 (cs.POLITICS_CITATION, "library"), (cs.HUMAN_SIDE_CITATION, "library"),
                 (cs.EINSTEIN_ON_PEACE_CITATION, "library"), (cs.PROQUEST_CITATION, "library"),
                 (cs.TRAVEL_DIARIES_CITATION, "library"), ("https://example.com/some-page", "unknown")]
        for url, expected in cases:
            with self.subTest(url=url):
                license, basis = cs.license_of({"source": "Essay", "title": "T", "url": url})
                self.assertEqual(license, expected)
                self.assertTrue(basis)

    def test_audited_exceptions_override_the_site_rules(self):
        from src import collect_sources as cs
        nobel = {"source": "Speech", "title": "T", "url": "https://www.gutenberg.org/cache/epub/69572/pg69572-images.html"}
        self.assertEqual(cs.license_of(nobel)[0], "copyrighted")  # Gutenberg's text is a 1967 translation
        roosevelt = {"source": "Letter", "title": "T", "url": "https://en.wikisource.org/wiki/Albert_Einstein_to_Franklin_D._Roosevelt_-_August_2,_1939"}
        self.assertEqual(cs.license_of(roosevelt)[0], "copyrighted")  # co-drafted by Szilard; PD status disputed
        epr = {"source": "Paper", "title": "T", "url": "https://inters.org/files/einsteinetal1935.pdf"}
        self.assertEqual(cs.license_of(epr)[0], "public-domain-us")

    def test_copyrighted_web_sources_are_summarized_unless_an_open_copy_covers_them(self):
        from src.summarize_library import library_items
        full = [{"source": "Book", "title": "Autobiographical Notes", "url": "u", "text": "t", "license": "copyrighted"},
                {"source": "Letter", "title": "L", "url": "u", "text": "t", "license": "library"},
                {"source": "Letter", "title": "Covered", "url": "u", "text": "t", "license": "library"},
                {"source": "Essay", "title": "Open", "url": "u", "text": "t", "license": "public-domain-us"}]
        self.assertEqual([i["title"] for i in library_items(full, {"Covered"})], ["Autobiographical Notes", "L"])

    def test_the_public_build_keeps_only_open_sources_and_adds_summaries_and_open_copies(self):
        from src import collect_sources as cs
        full = [{"source": "Wikipedia", "title": "W", "url": "https://en.wikipedia.org/wiki/W", "text": "w"},
                {"source": "Letter", "title": "L", "url": cs.POLITICS_CITATION, "text": "licensed"},
                {"source": "Essay", "title": "U", "url": "https://example.com/u", "text": "unknown"}]
        summaries = [{"source": "Summary", "title": "L (summary)", "url": cs.POLITICS_CITATION, "text": "s",
                      "license": "own-summary"}]
        copies = [{"source": "Essay", "title": "O", "url": "https://archive.org/o", "text": "o",
                   "license": "public-domain-us", "license_basis": "1930, published without renewal"}]
        public = cs.public_sources(cs.with_licenses(full), summaries, copies)
        self.assertEqual([s["title"] for s in public], ["W", "L (summary)", "O"])
        self.assertTrue(all(s["license"] in cs.PUBLIC_LICENSES for s in public))


class LicenseGuard(unittest.TestCase):
    """The committed corpus is safe to publish: every source is openly licensed and none is library text."""

    @classmethod
    def setUpClass(cls):
        from src import collect_sources as cs
        cls.cs = cs
        cls.sources = json.loads(cs.OUT_PATH.read_text())

    def test_every_public_source_has_an_allowed_license(self):
        bad = [(s["title"], s.get("license")) for s in self.sources if s.get("license") not in self.cs.PUBLIC_LICENSES]
        self.assertEqual(bad, [])

    def test_no_library_text_is_in_the_public_corpus(self):
        library = set(self.cs.LIBRARY_CITATIONS)
        leaked = [s["title"] for s in self.sources if s["url"] in library and s["source"] != "Summary"]
        self.assertEqual(leaked, [])

    @staticmethod
    def index_problems(chunks: list[dict], sources: list[dict]) -> list[str]:
        """Chunks that don't come from a public source (the index is what the app and the Docker image ship)."""
        from src.collect_sources import PUBLIC_LICENSES
        texts = {s["title"]: " ".join(s["text"].split()) for s in sources if s.get("license") in PUBLIC_LICENSES}
        problems = []
        for c in chunks:
            text = " ".join(c["text"].split())
            body = text.split(": ", 1)[1] if ": " in text[:40] else text  # a speaker label may be prepended
            source = texts.get(c["metadata"]["title"])
            if source is None or (text[:80] not in source and body[:80] not in source):
                problems.append(c["metadata"]["title"])
        return problems

    def test_the_shipped_index_holds_only_public_text(self):
        from src.memory_store import load_memory_store
        index = json.loads(Path("data/index/chunks.json").read_text())["chunks"]
        self.assertEqual(self.index_problems(index, self.sources), [])
        self.assertEqual(len(load_memory_store("data/index").chunks), len(index))

    def test_the_index_check_catches_text_from_elsewhere(self):
        foreign = [{"text": "Licensed words.", "metadata": {"title": "Einstein on Politics: A Letter"}},
                   {"text": "Changed words.", "metadata": {"title": self.sources[0]["title"]}}]
        self.assertEqual(len(self.index_problems(foreign, self.sources)), 2)

    def test_no_summary_copies_its_library_original(self):
        from src.summarize_library import FULL_SOURCES, copied_run
        if not FULL_SOURCES.exists():
            self.skipTest("the library originals are only on the owner's machine")
        originals = {s["title"]: s["text"] for s in json.loads(FULL_SOURCES.read_text())
                     if s.get("license") in ("library", "copyrighted")}
        for s in self.sources:
            if s["source"] == "Summary":
                title = s["title"].removesuffix(" (summary)").split(" (part ")[0]
                with self.subTest(title=s["title"]):
                    self.assertIn(title, originals)
                    self.assertIsNone(copied_run(s["text"], originals[title]))


class PatientSummaries(unittest.TestCase):
    def test_a_rate_limit_waits_and_retries_the_same_document(self):
        from src.llm import KeyQuota
        from src.summarize_library import summarize_patiently
        calls, waits = [], []

        def llm(prompt, temperature):
            calls.append(prompt)
            if len(calls) <= 2:
                raise KeyQuota("over quota")
            return LibrarySummaries.GOOD
        self.assertEqual(summarize_patiently(LibrarySummaries.ITEM, llm, sleep=waits.append), LibrarySummaries.GOOD)
        self.assertEqual(waits, [60, 60])

    def test_it_gives_up_after_the_last_wait(self):
        from src.llm import KeyQuota
        from src.summarize_library import summarize_patiently

        def llm(prompt, temperature):
            raise KeyQuota("daily quota spent")
        with self.assertRaises(KeyQuota):
            summarize_patiently(LibrarySummaries.ITEM, llm, sleep=lambda s: None, waits=(1, 2))

    def test_summaries_of_documents_no_longer_summarized_are_pruned(self):
        from src.summarize_library import prune
        done = [{"title": "Kept (summary)"}, {"title": "Now has an open copy (summary)"}]
        self.assertEqual(prune(done, [{"title": "Kept"}]), [{"title": "Kept (summary)"}])
