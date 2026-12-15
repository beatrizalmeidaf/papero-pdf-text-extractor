"""Text of fonts whose Unicode map gives other letters reads as unmapped: only OCR helps."""

from papero_extract.textlayer import SHIFTED_SHARE, shifted_share

PROSE = (
    "Ao pesquisar um resistor feito de um novo tipo de material, um cientista observou o "
    "comportamento mostrado no gráfico tensão versus corrente. Após a análise do gráfico, "
    "ele concluiu que a tensão em função da corrente é dada pela equação. O gráfico da "
    "resistência elétrica do resistor em função da corrente é apresentado abaixo, "
    "considerando as medidas realizadas durante todo o experimento no laboratório. "
) * 2
# ENEM 2018, 2º dia, Q108: the same question through the shifted fonts.
SHIFTED = (
    "Ao pesquisar um resistor feito de um novo tipo de material, um cientista observou o "
    "comportamento PRVWUDGR QR JUi¿FR WHQVmR versus corrente. $SyV D DQiOLVH GR JUi¿FR "
    "HOH FRQFOXLX TXH D WHQVmR HP IXQomR GD FRUUHQWH p GDGD SHOD HTXDomR. 2 JUi¿FR GD "
    "UHVLVWrQFLD HOpWULFD GR UHVLVWRU HP IXQomR GD FRUUHQWH p DSUHVHQWDGR DEDL[R. "
) * 3


def test_real_text_is_not_shifted():
    assert shifted_share(PROSE) < SHIFTED_SHARE
    english = "The past exists in records and in human memories, written down somewhere. " * 8
    assert shifted_share(english) < SHIFTED_SHARE


def test_text_of_shifted_fonts_is():
    assert shifted_share(SHIFTED) > SHIFTED_SHARE


def test_a_short_page_is_not_judged():
    assert shifted_share("PRVWUDGR QR JUi¿FR WHQVmR") == 0.0
