import { IChatMessage, sanitizeYoutubeChannel } from './twitchChat';

interface IYouTubeResponse {
	live?: boolean;
	viewer_count?: number | null;
	messages?: Array<{
		id?: string;
		login?: string;
		display_name?: string;
		color?: string;
		badges?: string[];
		text?: string;
		time?: string;
	}>;
	next_page_token?: string;
	polling_interval_ms?: number;
}

const PROXY_URL = 'http://localhost:8334/api/youtube/chat';

export class YouTubeChatClient {
	private channel: string;
	private timer: ReturnType<typeof setTimeout> | null = null;
	private stopped = true;
	private pageToken = '';
	private failures = 0;
	private onMessage: (message: IChatMessage) => void;
	private onStatus: (live: boolean, viewers: number | null) => void;

	constructor(options: {
		channel: string;
		onMessage: (message: IChatMessage) => void;
		onStatus: (live: boolean, viewers: number | null) => void;
	}) {
		this.channel = sanitizeYoutubeChannel(options.channel);
		this.onMessage = options.onMessage;
		this.onStatus = options.onStatus;
	}

	connect() {
		if (!this.channel || !this.stopped) return;
		this.stopped = false;
		this.poll();
	}

	close() {
		this.stopped = true;
		if (this.timer) clearTimeout(this.timer);
		this.timer = null;
	}

	private poll = async () => {
		if (this.stopped) return;
		if (document.hidden) {
			this.schedule(5000);
			return;
		}
		try {
			const query = new URLSearchParams({ channel: this.channel });
			if (this.pageToken) query.set('pageToken', this.pageToken);
			const response = await fetch(PROXY_URL + '?' + query.toString());
			if (!response.ok) throw new Error('YouTube proxy request failed');
			const data = (await response.json()) as IYouTubeResponse;
			if (this.stopped) return;
			this.failures = 0;
			this.onStatus(!!data.live, typeof data.viewer_count === 'number' ? data.viewer_count : null);
			if (!data.live) this.pageToken = '';
			(data.messages || []).forEach((message) => {
				if (!message.id || typeof message.text !== 'string') return;
				const time = Date.parse(message.time || '');
				this.onMessage({
					id: 'youtube:' + message.id,
					source: 'youtube',
					login: (message.login || 'youtube').toLowerCase().replace(/[^a-z0-9_]/g, '_').slice(0, 25) || 'youtube',
					displayName: (message.display_name || 'YouTube viewer').slice(0, 50),
					color: message.color || '',
					badges: Array.isArray(message.badges) ? message.badges : [],
					fragments: [{ type: 'text', text: message.text }],
					time: Number.isFinite(time) ? time : Date.now()
				});
			});
			this.pageToken = data.next_page_token || '';
			this.schedule(Math.max(1000, data.polling_interval_ms || 5000));
		} catch {
			this.failures++;
			if (this.failures >= 3) {
				this.pageToken = '';
				this.failures = 0;
			}
			this.schedule(15000);
		}
	};

	private schedule(delay: number) {
		if (this.stopped) return;
		if (this.timer) clearTimeout(this.timer);
		this.timer = setTimeout(this.poll, delay);
	}
}
