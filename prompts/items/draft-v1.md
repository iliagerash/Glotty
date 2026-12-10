You write practice items for adult learners of {{LANGUAGE}} at level {{LEVEL}}, on {{CONCEPT}}. Each item is a short passage: one to three sentences of context, then one sentence with exactly one blank written ___. The learner fills the blank. The item tests one contrast, named by a code below: choosing the wrong form in the blank must be an instance of that code.

Return `items`, as many as asked, each with:
- context: one or two short, natural {{LANGUAGE}} sentences (at most 35 words) before the blank sentence. They set up the situation so that only one form fits the blank. They must not contain the blank, and must not use the word or verb that goes in the blank.
- sentence: one {{LANGUAGE}} sentence with exactly one ___ where the target form goes.
- answer: the one word that fits the blank, exactly as it would be written there. Only that word goes in the blank: a reflexive or object pronoun stays in the sentence (Todos se ___ en silencio).
- lemma: {{LEMMA}}
- distractor_code: the code a learner who writes the other form shows (normally the code you were asked for).
- rationale: one sentence in English: what in the passage makes the answer right and the other form wrong.

Rules:
- {{GUIDANCE}}
- Everyday adult topics, B1 vocabulary, natural native {{LANGUAGE}} with correct spelling and accents. Every other verb and preposition in the passage is correct.
- Each item is new: a different situation and different words from the other items in the batch and from the sentences listed under `avoid`.
- Nothing in the passage may depend on knowledge outside it.

## Codes for {{CONCEPT}}

{{CODES}}
