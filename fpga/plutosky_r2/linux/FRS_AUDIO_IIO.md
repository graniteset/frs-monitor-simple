# Separate FRS audio IIO endpoint

The board-independent FRS DSP bridge now needs a second IIO/DMA endpoint.
The stock AD936x receive path remains `cpack -> axi_ad9361_adc_dma ->
cf-ad9361-lpc`, preserving the normal raw-IQ scan format for `iio_readdev`.
Do not set `graniteset,frs-packed-audio-v1` on the stock `cf-ad9361-lpc`
node and do not disconnect its packer from the original DMA.

`frs_audio_iio.c` is the distinct `graniteset,frs-audio-iio-v1` platform
driver. It advertises IIO channel ID `data0`, type `generic_data`, unsigned
64-bit storage, little endian, and `extend_name = "frs_record_pair"`. The
channel transports the existing FRS DMA ABI (two 21-bit channel/audio records
per 64-bit word); it is not a sensor value. The separate DMA channel is named
`rx`, so the existing Go reader can select `frs-audio data0` without changing
the raw-IQ device.

Apply `0002-frs-audio-iio-endpoint.patch` to the disposable ADI Linux 5.15
source. The build script enables `CONFIG_FRS_AUDIO_IIO=y` as the single
expected FRS-specific delta from the captured stock kernel config; its
config-drift check rejects any other unexpected changes. It also requires
`CONFIG_IIO_BUFFER_DMAENGINE=y`. Prefer built-in (`y`) for the first board
image so the endpoint is present before the server starts without depending on
module packaging/loading. Do not apply the legacy
`0001-cf-axi-adc-frs-payload-iio.patch` for the dual-stream image; that patch
changes the stock raw-IQ device's scan ABI.

The driver uses the pinned ADI Linux 5.15 DMAengine APIs. Importantly,
`devm_iio_dmaengine_buffer_setup()` in that tree passes `NULL` buffer ops, and
the generic default submit ops are compiled out. This endpoint therefore
allocates the IIO DMAengine buffer with an explicit `DMA_DEV_TO_MEM` submit
callback. Its abort callback calls `dmaengine_terminate_sync()` and returns
active blocks; the managed IIO registration is unwound before its managed DMA
channel/buffer on unbind.

`frs-audio-iio.dtso` adds a second FIFO-source AXI-DMAC at `0x7c440000` and a
separate IIO consumer node referencing its `rx` channel. That address and
interrupt 58 (PS IRQ input 14) are candidates from the vendor address/interrupt
map; the matching Vivado design must still instantiate the second DMAC, wire
its 64-bit FIFO input, connect its memory master to an enabled PS HP port, and
drive IRQ input 14. The overlay does not change the stock ADC-DMA or ADC-IIO
nodes. The clock-controller phandle is fixed to 2 because the verified stock
DTB lacks `__symbols__`; the overlay test checks this assumption before merge.

The same consumer node also maps the read-only FRS status register at
`0x7c450000`, which the driver exports as `status` under the `frs-audio` IIO
device. The single word has sticky bits 0–5 for ADC/FIFO loss, I/Q pairing
mismatch, audio-DMAC FIFO rejection, band 1 overrun, band 2 overrun, and invalid
channel respectively; bits 31–6 read zero. Writes are rejected. Each event is
latched in its source clock domain then crossed through per-bit two-flop
synchronizers. Flags clear only on source reset and indicate occurrence, not
event counts. Stock raw-IQ DMA internal errors and FRS memory-side DMA errors
are not included. `ci/test_frs_status_axi_lite.py` and the status RTL bench
verify source-level behavior and mapping, not a hardware readback.

## Checks

Run the source checks with:

```sh
python3 ci/test_frs_audio_iio_driver.py
python3 ci/test_frs_audio_iio_overlay.py \
  --base-dtb work/backups/plutosky_sd_2026-09-26/devicetree.dtb
```

The overlay check compiles and applies the fragment to a temporary merged DTB,
then confirms the new endpoint/provider and that the stock raw-IQ IIO node is
still ordinary `adi,axi-ad9361-6.00.a`. These checks do not prove Vivado
connectivity, Linux DMA runtime operation, or hardware sample correctness.
