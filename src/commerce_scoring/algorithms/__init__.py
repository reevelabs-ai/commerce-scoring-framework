"""Score mathematics, independent of the entity model and of any channel.

* ``rvi``  — Retrieval Visibility Index (numpy + scipy)
* ``qai``  — Question Answerability Index (+ ``qai_questions``, ``qai_scorers``; LLMs via the ``llm`` extra)
* ``pcc``  — Persuasion Cue Coverage (pure Python)
* ``evg``  — Expected Visibility Gain (numpy; Route B needs the ``ml`` extra)

Modules are imported lazily by the metric adapters, so ``import commerce_scoring``
stays light.
"""
