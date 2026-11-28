import { classNames, widgetSettings } from './../../lib/utils';
import {
	IWidgetSetting,
	lowPerformanceMode,
	showAllMode,
	hudApp
} from '../app/app';
import {
	TwitchChatClient,
	IChatMessage,
	fetchStreamStatus,
	IStreamStatus,
	sanitizeChannel,
	serializeHistory,
	parseHistory,
	removeClearedMessage,
	removeClearedUserMessages
} from '../../lib/twitchChat';
import { YouTubeChatClient } from '../../lib/youtubeChat';
import { action, observable } from 'mobx';
import { observer } from 'mobx-react';
import _ from './../../translate';
import React from 'react';
import './twitchChat.scss';

interface IProps extends React.HTMLAttributes<HTMLDivElement> {
	settings: IWidgetSetting;
	channel: string;
	youtubeChannel: string;
	botLogins: string[];
}

const STATUS_POLL_MS = 60000;
const FADE_AFTER_MS = 60000;
const ZOOM_STEP = 0.05;
const ZOOM_STEP_SHIFT = 0.2;
const HISTORY_KEY = 'twitchChatHistory';
const HISTORY_SAVE_DEBOUNCE_MS = 1000;

const MOCK_MESSAGES: IChatMessage[] = [
	{
		id: 'mock1',
		source: 'twitch',
		login: 'bellof',
		displayName: 'S_Bellof',
		color: '#1E90FF',
		badges: ['moderator'],
		fragments: [{ type: 'text', text: 'Great pace this stint!' }],
		time: 0
	},
	{
		id: 'mock2',
		source: 'twitch',
		login: 'senna',
		displayName: 'Senna',
		color: '#FF4500',
		badges: ['subscriber'],
		fragments: [{ type: 'text', text: 'Box this lap? Tires look done' }],
		time: 0
	},
	{
		id: 'mock3',
		source: 'twitch',
		login: 'raceroom_fan',
		displayName: 'raceroom_fan',
		color: '',
		badges: [],
		fragments: [{ type: 'text', text: 'Hello from the grandstand 👋' }],
		time: 0
	}
];

const BADGE_LABELS: { [key: string]: string } = {
	broadcaster: 'B',
	moderator: 'M',
	vip: 'V',
	subscriber: 'S',
	founder: 'S',
	partner: 'P',
	staff: 'T'
};

// Keep usernames readable on the dark panel.
function readableColor(color: string) {
	const match = /^#([0-9a-f]{6})$/i.exec(color || '');
	if (!match) {
		return '#ff4d06';
	}
	const num = parseInt(match[1], 16);
	const r = (num >> 16) & 255;
	const g = (num >> 8) & 255;
	const b = num & 255;
	const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
	if (luminance >= 0.35) {
		return color;
	}
	const lift = (c: number) => Math.round(c + (255 - c) * 0.5);
	return `rgb(${lift(r)}, ${lift(g)}, ${lift(b)})`;
}

@observer
export default class TwitchChat extends React.Component<IProps> {
	@observable accessor messages: IChatMessage[] = [];
	@observable accessor connected = false;
	@observable accessor viewers = 0;
	@observable accessor live = false;
	@observable accessor youtubeViewers: number | null = null;
	@observable accessor youtubeLive = false;

	client: TwitchChatClient | null = null;
	youtubeClient: YouTubeChatClient | null = null;
	pending: IChatMessage[] = [];
	flushTimer: ReturnType<typeof setInterval> | null = null;
	statusTimer: ReturnType<typeof setInterval> | null = null;
	historySaveTimer: ReturnType<typeof setTimeout> | null = null;
	statusRequest = 0;

	componentDidMount() {
		this.flushTimer = setInterval(
			this.flush,
			lowPerformanceMode ? 500 : 250
		);
		this.statusTimer = setInterval(this.pollStatus, STATUS_POLL_MS);
		// React doesn't unmount on a page reload, so save on pagehide too
		window.addEventListener('pagehide', this.onPageHide);
		this.start();
	}

	componentDidUpdate(prevProps: IProps) {
		if (prevProps.channel !== this.props.channel || prevProps.youtubeChannel !== this.props.youtubeChannel) {
			this.stop();
			this.start();
			return;
		}
		if (this.client) {
			this.client.hideBots = this.props.settings.subSettings.hideBots.enabled;
			this.client.showEmotes =
				this.props.settings.subSettings.showEmotes.enabled;
			this.client.botLogins = this.props.botLogins;
		}
	}

	componentWillUnmount() {
		window.removeEventListener('pagehide', this.onPageHide);
		this.flush();
		this.flushHistorySave();
		this.stop();
		if (this.flushTimer) {
			clearInterval(this.flushTimer);
		}
		if (this.statusTimer) {
			clearInterval(this.statusTimer);
		}
	}

	private get maxMessages() {
		return lowPerformanceMode ? 15 : 30;
	}

	@action
	private start() {
		this.pending = [];
		this.messages = [];
		this.viewers = 0;
		this.live = false;
		this.youtubeLive = false;
		this.youtubeViewers = null;
		const channel = sanitizeChannel(this.props.channel);
		const youtubeChannel = this.props.youtubeChannel;
		const sub = this.props.settings.subSettings;
		const scope = this.historyScope(channel, youtubeChannel);
		this.messages = this.loadHistory(scope);
		if (channel && youtubeChannel && !this.messages.length) this.messages = this.loadHistory(channel);
		if (channel) {
			this.client = new TwitchChatClient({ channel, onMessage: this.onMessage, onClearUser: this.onClearUser, onClearMessage: this.onClearMessage, onStatus: this.setConnected });
			this.client.hideBots = sub.hideBots.enabled;
			this.client.showEmotes = sub.showEmotes.enabled;
			this.client.botLogins = this.props.botLogins;
			this.client.connect();
			this.pollStatus();
		}
		if (youtubeChannel) {
			this.youtubeClient = new YouTubeChatClient({ channel: youtubeChannel, onMessage: this.onMessage, onStatus: this.setYoutubeStatus });
			this.youtubeClient.connect();
		}
	}

	private historyScope(twitch: string, youtube: string) {
		return youtube ? 'twitch:' + (twitch || '-') + '|youtube:' + youtube : twitch;
	}

	private loadHistory(channel: string): IChatMessage[] {
		const sub = this.props.settings.subSettings;
		try {
			return parseHistory(localStorage[HISTORY_KEY], channel, Date.now(), {
				maxMessages: this.maxMessages,
				showEmotes: sub.showEmotes.enabled,
				hideBots: sub.hideBots.enabled,
				botLogins: this.props.botLogins
			});
		} catch {
			return [];
		}
	}

	private saveHistory() {
		const channel = this.historyScope(sanitizeChannel(this.props.channel), this.props.youtubeChannel);
		if (!channel) {
			return;
		}
		try {
			localStorage[HISTORY_KEY] = serializeHistory(
				channel,
				this.messages,
				Date.now()
			);
		} catch {
			// Storage full or unavailable: history is a nice-to-have
		}
	}

	private scheduleHistorySave() {
		if (this.historySaveTimer) {
			clearTimeout(this.historySaveTimer);
		}
		this.historySaveTimer = setTimeout(() => {
			this.historySaveTimer = null;
			this.saveHistory();
		}, HISTORY_SAVE_DEBOUNCE_MS);
	}

	private flushHistorySave() {
		if (this.historySaveTimer) {
			clearTimeout(this.historySaveTimer);
			this.historySaveTimer = null;
		}
		this.saveHistory();
	}

	private onPageHide = () => {
		this.flush();
		this.flushHistorySave();
	};

	private stop() {
		this.statusRequest++;
		if (this.client) {
			this.client.close();
			this.client = null;
		}
		if (this.youtubeClient) { this.youtubeClient.close(); this.youtubeClient = null; }
	}

	private onMessage = (msg: IChatMessage) => {
		if (this.messages.some((existing) => existing.id === msg.id) || this.pending.some((existing) => existing.id === msg.id)) return;
		this.pending.push(msg);
		if (this.pending.length > this.maxMessages) {
			this.pending.splice(0, this.pending.length - this.maxMessages);
		}
	};

	@action
	private onClearUser = (login: string | null) => {
		if (login === null) {
			this.pending = [];
		} else {
			this.pending = removeClearedUserMessages(this.pending, login, 'twitch');
		}
		this.messages = removeClearedUserMessages(this.messages, login, 'twitch');
		this.flushHistorySave();
	};

	@action
	private onClearMessage = (id: string) => {
		this.pending = removeClearedMessage(this.pending, id, 'twitch');
		this.messages = removeClearedMessage(this.messages, id, 'twitch');
		this.flushHistorySave();
	};

	@action
	private setConnected = (connected: boolean) => {
		this.connected = connected || !!this.youtubeClient;
	};

	@action
	private setYoutubeStatus = (live: boolean, viewers: number | null) => {
		this.youtubeLive = live;
		this.youtubeViewers = viewers;
		this.connected = true;
	};

	@action
	private setStatus = (status: IStreamStatus) => {
		this.live = status.live;
		this.viewers = status.viewers;
	};

	// Batched so a busy channel doesn't re-render the HUD per message.
	@action
	private flush = () => {
		const fade = this.props.settings.subSettings.fadeOld.enabled;
		if (!this.pending.length && !fade) {
			return;
		}
		let next = this.pending.length
			? this.messages.concat(this.pending).sort((a, b) => a.time - b.time)
			: this.messages;
		this.pending = [];
		if (fade) {
			const cutoff = Date.now() - FADE_AFTER_MS;
			const fresh = next.filter((m) => m.time >= cutoff);
			if (fresh.length !== next.length) {
				next = fresh;
			}
		}
		if (next.length > this.maxMessages) {
			next = next.slice(next.length - this.maxMessages);
		}
		if (next !== this.messages) {
			this.messages = next;
			this.scheduleHistorySave();
		}
	};

	// Polled even when the viewer count is hidden: it drives the live dot.
	private pollStatus = () => {
		const channel = sanitizeChannel(this.props.channel);
		if (!channel || document.hidden) {
			return;
		}
		const request = ++this.statusRequest;
		fetchStreamStatus(channel).then((status) => {
			// Ignore answers for a channel we already switched away from,
			// and keep the last known state when the answer is unknown.
			if (status && request === this.statusRequest) {
				this.setStatus(status);
			}
		});
	};

	private stopDrag = (e: React.MouseEvent) => {
		e.stopPropagation();
	};

	private zoomIn = (e: React.MouseEvent) => {
		this.zoom(e, 1);
	};

	private zoomOut = (e: React.MouseEvent) => {
		this.zoom(e, -1);
	};

	private zoom(e: React.MouseEvent, direction: number) {
		e.stopPropagation();
		if (hudApp) {
			hudApp.adjustZoom(
				this.props.settings.id,
				direction * (e.shiftKey ? ZOOM_STEP_SHIFT : ZOOM_STEP)
			);
		}
	}

	private renderMessage(msg: IChatMessage, showBadges: boolean) {
		return (
			<div
				key={msg.id}
				className={classNames('chatLine', { restored: msg.restored })}
			>
				<span className={'chatSource ' + msg.source} title={msg.source === 'youtube' ? 'YouTube' : 'Twitch'} aria-label={msg.source}>
					{msg.source === 'youtube' ? '▶' : 'T'}
				</span>
				{showBadges &&
					msg.badges.map((badge) =>
						BADGE_LABELS[badge] ? (
							<span key={badge} className={classNames('badge', badge)}>
								{BADGE_LABELS[badge]}
							</span>
						) : null
					)}
				<span
					className="chatUser"
					style={{ color: readableColor(msg.color) }}
				>
					{msg.displayName}
				</span>
				<span className="chatSep">: </span>
				{msg.fragments.map((fragment, i) =>
					fragment.type === 'emote' ? (
						<img
							key={i}
							className="emote"
							src={fragment.url}
							alt={fragment.alt}
							title={fragment.alt}
						/>
					) : (
						<span key={i}>{fragment.text}</span>
					)
				)}
			</div>
		);
	}

	render() {
		const sub = this.props.settings.subSettings;
		const channel = sanitizeChannel(this.props.channel);
		const messages = showAllMode && !this.messages.length
			? MOCK_MESSAGES
			: this.messages;
		const viewers = showAllMode && !channel ? 1234 : this.viewers;
		const isLocked = hudApp ? hudApp.lockHud : false;

		return (
			<div
				{...widgetSettings(this.props)}
				className={classNames('twitchChat', this.props.className, {
					darkBackground: sub.darkBackground.enabled
				})}
			>
				<div className="accentBar" />
				<div className="chatHeader">
					{channel || !this.props.youtubeChannel ? (
						<svg className="twitchGlyph" viewBox="0 0 24 24">
							<path d="M4.3 3 3 6.4v13.2h4.6V22h2.6l2.4-2.4h3.6L21 14.8V3H4.3zm15 10.9-2.8 2.8H12l-2.4 2.4v-2.4H5.8V4.7h13.5v9.2zM16.6 8.1v4.7h-1.7V8.1h1.7zm-4.6 0v4.7h-1.7V8.1H12z" />
						</svg>
					) : <span className="youtubeGlyph">▶</span>}
					<span className="chatChannel">
						{[channel ? 'Twitch: #' + channel : '', this.props.youtubeChannel ? 'YouTube: ' + this.props.youtubeChannel : ''].filter(Boolean).join(' · ') || (showAllMode ? '#sealhud' : _('Twitch Chat'))}
					</span>
					<span
						className={classNames('chatStatus', {
							live: this.live || this.youtubeLive || showAllMode
						})}
						title={this.live || this.youtubeLive || showAllMode ? 'LIVE' : 'Offline'}
					/>
					<span className="chatSpacer" />
					{sub.showViewers.enabled && (channel || showAllMode) && (
						<span className="chatViewers twitchCount" title="Twitch viewers">
							<svg className="eyeIcon" viewBox="0 0 24 24">
								<path d="M12 5C6.5 5 2.7 9.2 1.5 12c1.2 2.8 5 7 10.5 7s9.3-4.2 10.5-7C21.3 9.2 17.5 5 12 5zm0 11.5A4.5 4.5 0 1 1 12 7.5a4.5 4.5 0 0 1 0 9zm0-7a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z" />
							</svg>
							{viewers.toLocaleString()}
						</span>
					)}
					{sub.showViewers.enabled && this.props.youtubeChannel && (
						<span className="chatViewers youtubeCount" title="YouTube viewers">
							<span className="countSource youtube">▶</span>
							{this.youtubeViewers === null ? '—' : this.youtubeViewers.toLocaleString()}
						</span>
					)}
					{!isLocked && (
						<span className="chatZoom">
							<button
								className="zoomButton"
								onMouseDown={this.stopDrag}
								onClick={this.zoomOut}
								title={_('Zoom Out')}
							>
								−
							</button>
							<button
								className="zoomButton"
								onMouseDown={this.stopDrag}
								onClick={this.zoomIn}
								title={_('Zoom In')}
							>
								+
							</button>
						</span>
					)}
				</div>
				<div className="chatBody">
					{!channel && !this.props.youtubeChannel && !showAllMode ? (
						<div className="chatPlaceholder">
							{_('Set Twitch or YouTube channel in Settings')}
						</div>
					) : channel && !this.connected && !messages.length ? (
						<div className="chatPlaceholder">{_('Connecting…')}</div>
					) : (
						messages.map((msg) =>
							this.renderMessage(msg, sub.showBadges.enabled)
						)
					)}
				</div>
			</div>
		);
	}
}
