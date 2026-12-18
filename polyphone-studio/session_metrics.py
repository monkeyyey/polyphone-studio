from unicodedata import normalize


def written_characters(text):
    """Retain letters and numbers with their original positions."""
    for position, character in enumerate(text):
        for standard in normalize("NFKC", character).casefold():
            if standard.isalnum():
                yield position, standard


def recognition_counts(reference, transcript, targets):
    reference_chars = list(written_characters(reference))
    recognised = [character for _, character in written_characters(transcript)]
    row_count, col_count = len(reference_chars), len(recognised)
    distance = [[0] * (col_count + 1) for _ in range(row_count + 1)]
    distance[0] = list(range(col_count + 1))
    for row, (_, expected) in enumerate(reference_chars, 1):
        distance[row][0] = row
        for col, heard in enumerate(recognised, 1):
            distance[row][col] = min(
                distance[row - 1][col] + 1,
                distance[row][col - 1] + 1,
                distance[row - 1][col - 1] + (expected != heard),
            )

    substitutions = deletions = insertions = correct_targets = 0
    positions = {target["index"] for target in targets}
    row, col = row_count, col_count
    # Prefer a diagonal on ties so the same transcript always scores the same.
    while row or col:
        if row and col:
            position, expected = reference_chars[row - 1]
            different = expected != recognised[col - 1]
            if distance[row][col] == distance[row - 1][col - 1] + different:
                substitutions += different
                correct_targets += not different and position in positions
                row -= 1
                col -= 1
                continue
        if row and distance[row][col] == distance[row - 1][col] + 1:
            deletions += 1
            row -= 1
        else:
            insertions += 1
            col -= 1
    return substitutions, deletions, insertions, row_count, correct_targets, len(positions)
