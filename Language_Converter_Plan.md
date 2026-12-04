# Language Converter Agent: Plan

Flowchart: `Language_Converter_Flowchart.drawio`

## Goal

Take English text or a Word file, produce a speech in Hindi, Tamil, Malayalam and Telugu, apply a user-defined exception word list, and return the result in the same form as the input.

## Steps

| # | Step | What happens |
|---|------|--------------|
| 1 | Prepare text | Read the string or .docx, clean it, split it into sentences. For Word files, remember where each piece of text came from. |
| 2 | Tag exception words | Replace each listed word with a tag such as `[[W1]]`. |
| 3 | Translate | Translate into the 4 languages, in parallel. |
| 4 | Semi-ready speech | 4 drafts with the tags still inside. |
| 5 | Replace exception words | Replace each tag with the listed word for that language. |
| Check | Verify | Every tag is replaced, and the count matches the input. If not, retry the sentence up to 2 times, then flag it. |
| 6 | Grammar polish | Fix word endings and sentence flow around the replaced words, then re-check that the listed words are unchanged. |
| 7 | Human review | A person checks, edits flagged lines and approves. |
| 8 | Output | Text input gives text output. Word input gives 4 Word files with the same layout. |

## Why words are tagged before translation

If the English text is translated first, a listed word may come out in several different forms, so it cannot be found reliably afterwards. Tagging it first (step 2) means step 5 knows exactly where it is. The replacement still happens after the semi-ready speech.

Translation can sometimes change or drop a tag, which is why the check after step 5 is needed. Tamil, Malayalam and Telugu attach endings to words, so step 6 is needed too. After step 6, run the check again to confirm the listed words were not altered.

## Exception word list

One saved list, used for every speech. Users can add new words at any time, and edit existing ones. It can be stored as an Excel sheet.

Adding a word:
1. Enter the English word and its replacement for each of the 4 languages.
2. The agent checks whether the word is already in the list. If it is, the user edits that entry instead of creating a second one.
3. If a language is left blank, the agent asks the user to fill it before saving.
4. The word is saved and applies to all later speeches. To apply it to a speech already processed, run that speech again. Save any manual review edits first, as a new run creates fresh drafts.

The rows below are examples only; have a native speaker confirm the words.

| English word | Hindi | Tamil | Malayalam | Telugu |
|---|---|---|---|---|
| Company | कंपनी | கம்பெனி | കമ്പനി | కంపెనీ |
| Budget | बजट | பட்ஜெட் | ബജറ്റ് | బడ్జెట్ |

To keep a word in English, type the English word in that language's column.

Matching rules to decide: ignore capital letters or not, match whole words only, match longer phrases first, and how to treat plurals.

## Suggested tools (Python)

| Need | Option |
|---|---|
| Read and write Word files | `python-docx` |
| Read the exception list | `openpyxl` |
| Translation and grammar polish | An LLM API (such as Claude), or a translation service (Google, Azure, or the open-source IndicTrans2) |
| User screen | Streamlit: paste text or upload a file, then download the results |

Compare translation quality on your own sample speeches before choosing a service. If the content is confidential, check the service's data policy first.

## Build phases

1. Text input, 4 translations, text output.
2. Saved exception list with add and edit, tagging, replacement and check.
3. Word input and output. Keeping bold or italics inside a sentence is the hardest part, because Word stores a paragraph as separate formatted pieces.
4. Grammar polish and review screen.
5. Testing with real speeches and native speakers.

## Decisions

- The speech is written text only. No audio.
- The exception word list is saved and reused, and users can add words to it.

## Open question

1. Is human review required every time, or only for flagged lines? The plan currently reviews every speech.
