.PHONY: help test self-test benchmark fpga-test fpga-dma-collision-test test-dma-e2e armv7-web

# The store-and-forward collision regression is compiled against the exact
# ADI sources used by the PlutoSky build. CI checks out this pinned vendor tree;
# local users may set FRS_VENDOR_ROOT to their staged source tree.
FRS_VENDOR_ROOT ?= work/vendor_plutosky_r2
ADI_HDL_ROOT = $(FRS_VENDOR_ROOT)/src/hdl/library
FRS_WEB_ARMV7_OUT ?= web_go/frs-web-armv7

help:
	@echo "make test       Run unit and dashboard tests"
	@echo "make self-test  Run the synthetic-IQ DSP/squelch check"
	@echo "make benchmark  Measure maximum DSP realtime factor"
	@echo "make fpga-test  Simulate board-independent FPGA source/mux and receiver DSP (Icarus Verilog)"
	@echo "make fpga-dma-collision-test  Check the pinned ADI store-and-forward DMA BRAM addresses (requires vendor source)"
	@echo "make test-dma-e2e  Simulate RTL DMA words, ingest them, and check Go HTTP audio endpoints"
	@echo "make armv7-web   Build the Zynq ARMv7 Go server with Go JSON v1 compatibility"

armv7-web:
	mkdir -p "$(dir $(FRS_WEB_ARMV7_OUT))"
	cd web_go && GOEXPERIMENT=none GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0 \
		go build -trimpath -buildvcs=false -ldflags='-s -w -buildid=' \
		-o "$(abspath $(FRS_WEB_ARMV7_OUT))" .
	@go version -m "$(abspath $(FRS_WEB_ARMV7_OUT))" | grep -Fq 'GOEXPERIMENT=none' || \
		{ echo "ARMv7 server is missing GOEXPERIMENT=none; refusing release artifact" >&2; exit 1; }

test:
	python3 -m unittest tests.test_web_dashboard

self-test:
	./frs_all_channels.py --self-test

benchmark:
	./frs_all_channels.py --benchmark-dsp --run-seconds 20

fpga-test:
	iverilog -g2012 -s tb_frs_fifo_wr_hold_delay -o /tmp/frs_tb_fifo_wr_hold_delay fpga/frs_fifo_wr_hold_delay.sv fpga/tb_frs_fifo_wr_hold_delay.sv
	vvp /tmp/frs_tb_fifo_wr_hold_delay
	iverilog -g2012 -s tb_iq_stream -o /tmp/frs_tb_iq_stream fpga/iq_test_source.sv fpga/axis_iq_mux.sv fpga/tb_iq_stream.sv
	vvp /tmp/frs_tb_iq_stream
	iverilog -g2012 -s tb_ad9361_rx_adapter -o /tmp/frs_tb_ad9361_rx_adapter fpga/frs_ad9361_rx_adapter.sv fpga/tb_ad9361_rx_adapter.sv
	vvp /tmp/frs_tb_ad9361_rx_adapter
	python3 -m unittest ci.test_frs_fifo_reset_isolation
	iverilog -g2012 -s tb_frs_async_fifo_xpm_reset -o /tmp/frs_tb_async_fifo_xpm_reset fpga/frs_async_fifo.sv fpga/tb_frs_async_fifo_xpm_reset.sv
	vvp /tmp/frs_tb_async_fifo_xpm_reset
	iverilog -g2012 -s tb_frs_async_fifo -o /tmp/frs_tb_async_fifo fpga/frs_async_fifo.sv fpga/tb_frs_async_fifo.sv
	vvp /tmp/frs_tb_async_fifo
	iverilog -g2012 -s tb_frs_status_axi_lite -o /tmp/frs_tb_status_axi_lite fpga/frs_status_axi_lite.sv fpga/tb_frs_status_axi_lite.sv
	vvp /tmp/frs_tb_status_axi_lite
	iverilog -g2012 -s tb_frs_ad9361_dma_bridge -o /tmp/frs_tb_ad9361_dma_bridge fpga/iq_test_source.sv fpga/frs_fm_test_source.sv fpga/axis_iq_mux.sv fpga/band_ddc_decimator.sv fpga/sparse_channelizer.sv fpga/axis_rr_merge2_iq.sv fpga/complex_squelch.sv fpga/quadrature_demod.sv fpga/fm_deemphasis.sv fpga/audio_fir_decimator.sv fpga/frs_channel_audio.sv fpga/frs_multi_channel_audio.sv fpga/frs_receive_core.sv fpga/frs_async_fifo.sv fpga/frs_ad9361_rx_adapter.sv fpga/frs_ad9361_dma_bridge.sv fpga/tb_frs_ad9361_dma_bridge.sv
	vvp /tmp/frs_tb_ad9361_dma_bridge
	iverilog -g2012 -s tb_frs_plutosky_r2_stream -o /tmp/frs_tb_plutosky_r2_stream fpga/iq_test_source.sv fpga/axis_iq_mux.sv fpga/plutosky_r2/frs_plutosky_r2_stream.sv fpga/plutosky_r2/tb_frs_plutosky_r2_stream.sv
	vvp /tmp/frs_tb_plutosky_r2_stream
	iverilog -g2012 -s tb_band_ddc -o /tmp/frs_tb_band_ddc fpga/band_ddc_decimator.sv fpga/tb_band_ddc.sv
	vvp /tmp/frs_tb_band_ddc
	iverilog -g2012 -s tb_band_ddc -Ptb_band_ddc.BAND2=1 -o /tmp/frs_tb_band_ddc2 fpga/band_ddc_decimator.sv fpga/tb_band_ddc.sv
	vvp /tmp/frs_tb_band_ddc2
	iverilog -g2012 -s tb_sparse_channelizer -o /tmp/frs_tb_sparse_channelizer fpga/sparse_channelizer.sv fpga/tb_sparse_channelizer.sv
	vvp /tmp/frs_tb_sparse_channelizer
	iverilog -g2012 -s tb_complex_squelch -o /tmp/frs_tb_complex_squelch fpga/complex_squelch.sv fpga/tb_complex_squelch.sv
	vvp /tmp/frs_tb_complex_squelch
	iverilog -g2012 -s tb_quadrature_demod -o /tmp/frs_tb_quadrature_demod fpga/quadrature_demod.sv fpga/tb_quadrature_demod.sv
	vvp /tmp/frs_tb_quadrature_demod
	iverilog -g2012 -s tb_fm_deemphasis -o /tmp/frs_tb_fm_deemphasis fpga/fm_deemphasis.sv fpga/tb_fm_deemphasis.sv
	vvp /tmp/frs_tb_fm_deemphasis
	iverilog -g2012 -s tb_audio_fir_decimator -o /tmp/frs_tb_audio_fir_decimator fpga/audio_fir_decimator.sv fpga/tb_audio_fir_decimator.sv
	vvp /tmp/frs_tb_audio_fir_decimator
	iverilog -g2012 -s tb_frs_channel_audio -o /tmp/frs_tb_frs_channel_audio fpga/complex_squelch.sv fpga/quadrature_demod.sv fpga/fm_deemphasis.sv fpga/audio_fir_decimator.sv fpga/frs_channel_audio.sv fpga/tb_frs_channel_audio.sv
	vvp /tmp/frs_tb_frs_channel_audio
	iverilog -g2012 -s tb_axis_rr_merge2_iq -o /tmp/frs_tb_axis_rr_merge2_iq fpga/axis_rr_merge2_iq.sv fpga/tb_axis_rr_merge2_iq.sv
	vvp /tmp/frs_tb_axis_rr_merge2_iq
	iverilog -g2012 -s tb_frs_multi_channel_audio -o /tmp/frs_tb_frs_multi_channel_audio fpga/frs_multi_channel_audio.sv fpga/tb_frs_multi_channel_audio.sv
	vvp /tmp/frs_tb_frs_multi_channel_audio
	iverilog -g2012 -s tb_frs_receive_core -o /tmp/frs_tb_frs_receive_core fpga/band_ddc_decimator.sv fpga/sparse_channelizer.sv fpga/axis_rr_merge2_iq.sv fpga/frs_multi_channel_audio.sv fpga/frs_receive_core.sv fpga/tb_frs_receive_core.sv
	vvp /tmp/frs_tb_frs_receive_core
	iverilog -g2012 -s tb_frs_receive_bursts -o /tmp/frs_tb_frs_receive_bursts fpga/band_ddc_decimator.sv fpga/sparse_channelizer.sv fpga/axis_rr_merge2_iq.sv fpga/frs_multi_channel_audio.sv fpga/frs_receive_core.sv fpga/tb_frs_receive_bursts.sv
	vvp /tmp/frs_tb_frs_receive_bursts
	iverilog -g2012 -s tb_frs_receive_6p4 -o /tmp/frs_tb_frs_receive_6p4 fpga/band_ddc_decimator.sv fpga/sparse_channelizer.sv fpga/axis_rr_merge2_iq.sv fpga/frs_multi_channel_audio.sv fpga/frs_receive_core.sv fpga/tb_frs_receive_bursts.sv fpga/tb_frs_receive_6p4.sv
	vvp /tmp/frs_tb_frs_receive_6p4
	iverilog -g2012 -s tb_frs_receive_overrun -o /tmp/frs_tb_frs_receive_overrun fpga/band_ddc_decimator.sv fpga/sparse_channelizer.sv fpga/axis_rr_merge2_iq.sv fpga/frs_multi_channel_audio.sv fpga/frs_receive_core.sv fpga/tb_frs_receive_overrun.sv
	vvp /tmp/frs_tb_frs_receive_overrun
	@if test -f "$(ADI_HDL_ROOT)/axi_dmac/axi_dmac_burst_memory.v"; then \
		$(MAKE) --no-print-directory fpga-dma-collision-test FRS_VENDOR_ROOT="$(FRS_VENDOR_ROOT)"; \
	else \
		echo "SKIP: REQP-181 vendor-DMAC collision regression (set FRS_VENDOR_ROOT to the pinned PlutoSky-R2 source tree)"; \
	fi
	iverilog -g2012 -s frs_receive_core -o /tmp/frs_receive_core fpga/band_ddc_decimator.sv fpga/sparse_channelizer.sv fpga/axis_rr_merge2_iq.sv fpga/frs_multi_channel_audio.sv fpga/frs_receive_core.sv

fpga-dma-collision-test:
	test -f "$(ADI_HDL_ROOT)/axi_dmac/axi_dmac_burst_memory.v"
	iverilog -g2012 -s tb_axi_dmac_burst_collision -I"$(ADI_HDL_ROOT)/axi_dmac" -o /tmp/frs_tb_axi_dmac_collision fpga/plutosky_r2/tb_axi_dmac_burst_collision.sv "$(ADI_HDL_ROOT)/axi_dmac/axi_dmac_burst_memory.v" "$(ADI_HDL_ROOT)/axi_dmac/axi_dmac_resize_src.v" "$(ADI_HDL_ROOT)/axi_dmac/axi_dmac_resize_dest.v" "$(ADI_HDL_ROOT)/common/ad_mem_asym.v" "$(ADI_HDL_ROOT)/util_cdc/sync_bits.v"
	vvp /tmp/frs_tb_axi_dmac_collision

test-dma-e2e:
	cd web_go && FRS_RTL_E2E=1 go test -run '^TestRTLDMAToGoHTTP$$' -count=1 -v
