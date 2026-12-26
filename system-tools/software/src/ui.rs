use common::Failure;
use std::io::{BufRead, Write};

pub fn usage(message: impl Into<String>) -> Failure {
    Failure::with_code(2, message)
}

pub fn prompt(
    input: &mut impl BufRead,
    output: &mut impl Write,
    question: &str,
) -> Result<String, Failure> {
    write!(output, "{question}")?;
    output.flush()?;
    let mut answer = String::new();
    input.read_line(&mut answer)?;
    Ok(answer.trim().to_owned())
}

pub fn pick(
    input: &mut impl BufRead,
    output: &mut impl Write,
    choices: &[(String, String)],
    multi: bool,
    question: &str,
) -> Result<Vec<String>, Failure> {
    for (index, (_, label)) in choices.iter().enumerate() {
        writeln!(output, "{}. {label}", index + 1)?;
    }
    let answer = prompt(input, output, question)?;
    if answer.is_empty() || answer == "0" {
        return Ok(Vec::new());
    }

    let mut selected = Vec::new();
    for part in answer.split(|character: char| character.is_whitespace() || character == ',') {
        if part.is_empty() {
            continue;
        }
        let number = part
            .parse::<usize>()
            .map_err(|_| usage("choose listed numbers, or press Enter to cancel"))?;
        let choice = choices
            .get(
                number
                    .checked_sub(1)
                    .ok_or_else(|| usage("choice numbers start at 1"))?,
            )
            .ok_or_else(|| usage("choice number is not in the list"))?;
        if !selected.iter().any(|item| item == &choice.0) {
            selected.push(choice.0.clone());
        }
    }
    if selected.is_empty() {
        return Ok(Vec::new());
    }
    if !multi && selected.len() != 1 {
        return Err(usage("choose one number"));
    }
    Ok(selected)
}
