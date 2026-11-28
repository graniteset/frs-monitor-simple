// SPDX-License-Identifier: GPL-2.0
/*
 * IIO endpoint for the FRS audio DMA stream.
 *
 * This is intentionally separate from cf_axi_adc: the stock AD936x IIO
 * device and its ADC DMA remain the raw-IQ path.  This platform driver only
 * attaches a generic 64-bit scan channel to its own DMAengine channel.
 */

#include <linux/bitops.h>
#include <linux/dmaengine.h>
#include <linux/err.h>
#include <linux/iio/buffer.h>
#include <linux/iio/buffer-dma.h>
#include <linux/iio/buffer-dmaengine.h>
#include <linux/iio/iio.h>
#include <linux/io.h>
#include <linux/ioport.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/sysfs.h>

struct frs_audio_iio_state {
	void __iomem *status_reg;
};

static ssize_t status_show(struct device *dev,
			   struct device_attribute *attr, char *buf)
{
	struct iio_dev *indio_dev = dev_to_iio_dev(dev);
	struct frs_audio_iio_state *state = iio_priv(indio_dev);

	return sysfs_emit(buf, "0x%08x\n", readl(state->status_reg));
}
static DEVICE_ATTR_RO(status);

static struct attribute *frs_audio_attributes[] = {
	&dev_attr_status.attr,
	NULL,
};

static const struct attribute_group frs_audio_attribute_group = {
	.attrs = frs_audio_attributes,
};

static int frs_audio_submit_block(struct iio_dma_buffer_queue *queue,
				  struct iio_dma_buffer_block *block)
{
	/* One opaque FRS record-pair word is one 64-bit scan datum. */
	block->block.bytes_used = block->block.size;

	return iio_dmaengine_buffer_submit_block(queue, block, DMA_DEV_TO_MEM);
}

static const struct iio_dma_buffer_ops frs_audio_dma_buffer_ops = {
	.submit = frs_audio_submit_block,
	.abort = iio_dmaengine_buffer_abort,
};

static const struct iio_chan_spec frs_audio_channels[] = {
	{
		.type = IIO_GENERIC_DATA,
		.indexed = 1,
		.channel = 0,
		.scan_index = 0,
		.extend_name = "frs_record_pair",
		.scan_type = {
			.sign = 'u',
			.realbits = 64,
			.storagebits = 64,
			.endianness = IIO_LE,
		},
	},
};

static const unsigned long frs_audio_scan_masks[] = {
	BIT(0),
	0,
};

static const struct iio_info frs_audio_iio_info = {
	.attrs = &frs_audio_attribute_group,
};

static int frs_audio_iio_probe(struct platform_device *pdev)
{
	struct iio_dev *indio_dev;
	struct iio_buffer *buffer;
	struct frs_audio_iio_state *state;
	struct resource *status_res;
	int ret;

	indio_dev = devm_iio_device_alloc(&pdev->dev, sizeof(*state));
	if (!indio_dev)
		return -ENOMEM;
	state = iio_priv(indio_dev);
	status_res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
	if (!status_res)
		return dev_err_probe(&pdev->dev, -EINVAL,
				     "missing FRS status MMIO resource\n");
	state->status_reg = devm_ioremap_resource(&pdev->dev, status_res);
	if (IS_ERR(state->status_reg))
		return dev_err_probe(&pdev->dev, PTR_ERR(state->status_reg),
				     "failed to map FRS status register\n");

	indio_dev->name = "frs-audio";
	indio_dev->info = &frs_audio_iio_info;
	/* The attached DMAengine buffer advertises hardware-buffer mode only. */
	indio_dev->modes = INDIO_DIRECT_MODE | INDIO_BUFFER_HARDWARE;
	indio_dev->channels = frs_audio_channels;
	indio_dev->num_channels = ARRAY_SIZE(frs_audio_channels);
	indio_dev->available_scan_masks = frs_audio_scan_masks;

	/*
	 * Do not use devm_iio_dmaengine_buffer_setup() here: in this pinned 5.15
	 * tree that helper supplies NULL DMA buffer ops.  This endpoint needs an
	 * explicit submit callback and a synchronous abort callback so disable or
	 * unbind terminates the DMA before its coherent blocks/channel are freed.
	 */
	buffer = devm_iio_dmaengine_buffer_alloc(&pdev->dev, "rx",
						&frs_audio_dma_buffer_ops,
						indio_dev);
	if (IS_ERR(buffer))
		return dev_err_probe(&pdev->dev, PTR_ERR(buffer),
				     "failed to acquire FRS RX DMA channel\n");

	ret = iio_device_attach_buffer(indio_dev, buffer);
	if (ret)
		return dev_err_probe(&pdev->dev, ret,
				     "failed to attach FRS RX DMA buffer\n");

	return devm_iio_device_register(&pdev->dev, indio_dev);
}

static const struct of_device_id frs_audio_iio_of_match[] = {
	{ .compatible = "graniteset,frs-audio-iio-v1" },
	{ }
};
MODULE_DEVICE_TABLE(of, frs_audio_iio_of_match);

static struct platform_driver frs_audio_iio_driver = {
	.probe = frs_audio_iio_probe,
	.driver = {
		.name = "frs-audio-iio",
		.of_match_table = frs_audio_iio_of_match,
	},
};
module_platform_driver(frs_audio_iio_driver);

MODULE_AUTHOR("GraniteSet FRS Monitor contributors");
MODULE_DESCRIPTION("IIO DMA capture endpoint for packed FRS audio records");
MODULE_LICENSE("GPL");
