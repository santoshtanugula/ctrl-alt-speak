# Fields check evidence (PR #99, popup-lists)

Crops of our own practice **Demo Form** window only, taken from the turn frame saved right after each `fields_check`. The check's own close-up is not saved, so these show the same form a moment later. 2x upscale.

| file | branch head | check | form at that moment | right? |
|---|---|---|---|---|
| c99c_form-mail-2-turn-03-seq11.png | f038623 | p 0.0, held 0 | plan not chosen | right hold |
| c99c_form-mail-2-turn-04-seq15.png | f038623 | p 0.0, held 1 | plan not chosen, city Hyderabad (mail said Jaipur), notes empty | right hold |
| c99b_form-3-turn-08-seq22.png | a4798ba | p 0.0, held 1 | newsletter ticked (task: no newsletter) | right hold |
| c99c_form-3-turn-05-seq11.png | f038623 | p 0.0, held 0 | city Hyderabad (wanted Chennai) | right hold |
| c99c_form-2-turn-07-seq22.png | f038623 | p 0.0, held 1 | see crop (run failed: city) | right hold |
| c99c_form-1-turn-11-seq29.png | f038623 | p 0.0, held 1 | see crop (run failed: city) | right hold |
| c99c_form-mail-3-turn-03-seq10.png | f038623 | **p 1.0** | **plan not chosen**, notes empty | **wrong accept** |
| c99c_form-mail-1-turn-10-seq27.png | f038623 | **p 1.0** | **plan not chosen** | **wrong accept** |

No held Submit had a complete form in these runs.

The likely cause of both wrong accepts is visible in the crops. The Plan radio buttons draw no indicator: "Basic Pro Team" look the same whether or not one is chosen, and a choice shows only as a faint lavender fill behind the word. The 2-close-up check read the unchosen row as filled.

## List close-up with ruler (popup-lists 28a1f5e), 150% screen

`list-ruler-form2.jpg`: the close-up `listruler.list_closeup` makes, rebuilt from the saved turn-2
frame of a live form run (frame masked to our own windows, 1280×720; display 1920×1080 physical;
list rect from the form's City box, 190 px tall). Ruler numbers are on the model's 0–1000 grid.
Row middles read ~722 Hyderabad, 742 Pune, 777 Chennai, 799 Kochi, 835 Jaipur, 860 Indore.
The model clicked y 859 that turn (wanted Indore): it landed on Indore.
