"""ADC0809 EOC timing and DAC latches."""

from sim.periph.adc0809 import ADC0809, CONVERSION_US
from sim.periph.dac import DACLatch


def start(adc, ch):
    adc.set_pins(ch, 1)          # ALE/SOC rising: latch address
    adc.set_pins(ch, 0)          # falling: start conversion


def test_ale_latches_channel_and_conversion_scales():
    adc = ADC0809()
    adc.inputs[2] = 3.0
    start(adc, 2)
    adc.advance(CONVERSION_US + 1)
    assert adc.data == round(3.0 / 5.0 * 255)


def test_eoc_low_for_100us_then_high():
    adc = ADC0809()
    adc.inputs[0] = 5.0
    assert adc.eoc == 1
    start(adc, 0)
    assert adc.eoc == 0                       # EOC drops when conversion starts
    adc.advance(50)
    assert adc.eoc == 0
    adc.advance(49)
    assert adc.eoc == 0                       # 99 us: still converting
    adc.advance(2)
    assert adc.eoc == 1                       # > 100 us: done
    assert adc.data == 255


def test_data_is_sampled_at_start_of_conversion():
    adc = ADC0809()
    adc.inputs[1] = 1.0
    start(adc, 1)
    adc.inputs[1] = 4.0                       # changes during conversion are ignored
    adc.advance(200)
    assert adc.data == 51


def test_dac_latch_is_write_only():
    dac = DACLatch()
    dac.write(0, 0x60)
    assert dac.value == 0x60
    assert dac.read(0) == 0xFF
