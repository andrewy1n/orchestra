const SOLID = "svg, img, video, canvas, iframe, [data-bone]";
const CONTROLS = "[data-slot=button], input, select, textarea";
const TEXT_BONE_HEIGHT = 0.62;
const LARGEST_ICON = 48;

interface Bone {
	box: DOMRect;
	radius: string;
}

function clip(box: DOMRect, bounds: DOMRect | null): DOMRect {
	if (!bounds) return box;
	const left = Math.max(box.left, bounds.left);
	const right = Math.min(box.right, bounds.right);
	return new DOMRect(left, box.top, Math.max(0, right - left), box.height);
}

function textBones(node: Text, parent: Element): Bone[] {
	const range = document.createRange();
	range.selectNodeContents(node);
	const clipped = getComputedStyle(parent).overflowX !== "visible";
	const bounds = clipped ? parent.getBoundingClientRect() : null;
	return [...(range.getClientRects?.() ?? [])].map((line) => {
		const height = line.height * TEXT_BONE_HEIGHT;
		const thin = new DOMRect(
			line.left,
			line.top + (line.height - height) / 2,
			line.width,
			height,
		);
		return { box: clip(thin, bounds), radius: "" };
	});
}

function painted(style: CSSStyleDeclaration): boolean {
	const filled =
		style.backgroundColor !== "transparent" &&
		!style.backgroundColor.endsWith(", 0)");
	return (
		filled ||
		style.backgroundImage !== "none" ||
		Number.parseFloat(style.borderTopWidth) > 0
	);
}

function isBlock(node: Element, style: CSSStyleDeclaration): boolean {
	if (node.matches(SOLID)) return true;
	if (!painted(style)) return false;
	if (node.matches("button, a")) return true;
	return node.childElementCount === 0 && !node.textContent?.trim();
}

function measure(element: Element): Bone[] {
	return [...element.childNodes].flatMap((node) => {
		if (node instanceof Text)
			return node.data.trim() ? textBones(node, element) : [];
		if (!(node instanceof Element) || node.matches(".sr-only")) return [];
		const style = getComputedStyle(node);
		if (style.display === "contents") return measure(node);
		if (
			!node.checkVisibility({ visibilityProperty: true }) ||
			node.matches(CONTROLS)
		)
			return [];
		if (node.matches("svg")) {
			const { width, height } = node.getBoundingClientRect();
			if (Math.max(width, height) > LARGEST_ICON) {
				node.setAttribute("data-drawing", "");
				return [];
			}
		}
		if (!isBlock(node, style)) return measure(node);
		if (node instanceof HTMLElement || node instanceof SVGElement)
			node.style.opacity = "0";
		return [{ box: node.getBoundingClientRect(), radius: style.borderRadius }];
	});
}

export function bones(root: HTMLElement): () => void {
	const content = root.firstElementChild;
	const layer = root.lastElementChild;
	if (!(content instanceof HTMLElement) || !(layer instanceof HTMLElement))
		return () => {};
	if (typeof Element.prototype.checkVisibility !== "function") return () => {};
	let frame = 0;

	const paint = () => {
		const origin = layer.getBoundingClientRect();
		layer.replaceChildren(
			...measure(content)
				.filter(({ box }) => box.width > 1 && box.height > 1)
				.map(({ box, radius }) => {
					const bone = document.createElement("i");
					bone.className = "bone";
					bone.style.left = `${box.left - origin.left}px`;
					bone.style.top = `${box.top - origin.top}px`;
					bone.style.width = `${box.width}px`;
					bone.style.height = `${box.height}px`;
					if (radius && radius !== "0px") bone.style.borderRadius = radius;
					return bone;
				}),
		);
	};
	const schedule = () => {
		cancelAnimationFrame(frame);
		frame = requestAnimationFrame(paint);
	};

	const resize = new ResizeObserver(schedule);
	resize.observe(content);
	const changes = new MutationObserver(schedule);
	changes.observe(content, {
		subtree: true,
		childList: true,
		characterData: true,
	});
	void document.fonts?.ready.then(schedule);
	schedule();

	return () => {
		cancelAnimationFrame(frame);
		resize.disconnect();
		changes.disconnect();
	};
}
