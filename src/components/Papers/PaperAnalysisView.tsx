import { useState, useEffect, useRef } from 'react';
import {
  Brain,
  Network,
  FileText,
  Lightbulb,
  Wrench,
  FlaskConical,
  Quote,
  Image,
  Table,
  MessageSquare,
  Download,
  RefreshCw,
  Loader,
  AlertCircle,
  ExternalLink,
  ZoomIn,
  ZoomOut,
  Maximize
} from 'lucide-react';
import mermaid from 'mermaid';
import { InteractiveGraph } from './InteractiveGraph';
import { useAuth } from '../../contexts/AuthContext';
import { API_BASE_URL } from '../../lib/api';
import { supabase } from '../../lib/supabase';

// Initialize mermaid with latest version
mermaid.initialize({
  startOnLoad: true,
  theme: 'default',
  securityLevel: 'loose',
});

// Enhanced Mermaid component with zoom and pan
function Mermaid({ chart }: { chart: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [zoom, setZoom] = useState(1);
  const [isDragging, setIsDragging] = useState(false);
  const [position, setPosition] = useState({ x: 0, y: 0 });
  const [dragStart, setDragStart] = useState({ x: 0, y: 0 });

  useEffect(() => {
    if (ref.current && chart) {
      setError(null);
      const renderChart = async () => {
        try {
          const id = `mermaid-${Math.random().toString(36).substr(2, 9)}`;
          // Reset zoom and position when chart changes
          setZoom(1);
          setPosition({ x: 0, y: 0 });

          const { svg } = await mermaid.render(id, chart);
          if (ref.current) {
            ref.current.innerHTML = svg;
            // Remove hardcoded width/height from SVG to allow scaling
            const svgElement = ref.current.querySelector('svg');
            if (svgElement) {
              svgElement.style.maxWidth = 'none';
              svgElement.style.height = 'auto';
            }
          }
        } catch (err) {
          console.error('Mermaid render error:', err);
          setError(err instanceof Error ? err.message : 'Failed to render diagram');
        }
      };
      renderChart();
    }
  }, [chart]);

  const handleMouseDown = (e: React.MouseEvent) => {
    setIsDragging(true);
    setDragStart({ x: e.clientX - position.x, y: e.clientY - position.y });
  };

  const handleMouseMove = (e: React.MouseEvent) => {
    if (!isDragging) return;
    setPosition({
      x: e.clientX - dragStart.x,
      y: e.clientY - dragStart.y
    });
  };

  const handleMouseUp = () => {
    setIsDragging(false);
  };

  if (error) {
    return (
      <div className="p-4 bg-red-50 border border-red-200 rounded">
        <p className="text-red-600 text-sm">Failed to render diagram: {error}</p>
        <details className="mt-2">
          <summary className="text-xs text-red-500 cursor-pointer">Show diagram code</summary>
          <pre className="mt-2 p-2 bg-white rounded text-xs overflow-auto">{chart}</pre>
        </details>
      </div>
    );
  }

  return (
    <div className="relative group">
      {/* Zoom Controls */}
      <div className="absolute top-2 right-2 flex gap-1 z-10 opacity-0 group-hover:opacity-100 transition-opacity">
        <button
          onClick={() => setZoom(prev => Math.min(prev + 0.2, 3))}
          className="p-1.5 bg-white border border-gray-200 rounded-lg shadow-sm hover:bg-gray-50 text-gray-600"
          title="Zoom In"
        >
          <ZoomIn className="w-4 h-4" />
        </button>
        <button
          onClick={() => setZoom(prev => Math.max(prev - 0.2, 0.5))}
          className="p-1.5 bg-white border border-gray-200 rounded-lg shadow-sm hover:bg-gray-50 text-gray-600"
          title="Zoom Out"
        >
          <ZoomOut className="w-4 h-4" />
        </button>
        <button
          onClick={() => {
            setZoom(1);
            setPosition({ x: 0, y: 0 });
          }}
          className="p-1.5 bg-white border border-gray-200 rounded-lg shadow-sm hover:bg-gray-50 text-gray-600"
          title="Reset"
        >
          <Maximize className="w-4 h-4" />
        </button>
      </div>

      <div
        ref={containerRef}
        className="bg-gray-50 rounded-lg overflow-hidden cursor-move border border-gray-100 h-[600px] flex items-center justify-center"
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={handleMouseUp}
      >
        <div
          ref={ref}
          className="mermaid-diagram transition-transform duration-75 ease-out origin-center scale-150"
          style={{
            transform: `translate(${position.x}px, ${position.y}px) scale(${zoom})`,
          }}
        />
      </div>
      <div className="mt-2 text-[10px] text-gray-400 text-center">
        💡 Drag to pan • Hover for zoom controls
      </div>
    </div>
  );
}

interface PaperAnalysisViewProps {
  paperId: string;
  communityId?: string;
  sessionId?: string;
  arxivId?: string;  // Optional: for direct URL analysis
  onClose?: () => void;
}

interface Analysis {
  id: string;
  paper_id: string;
  analysis_data: any;
  markdown_summary: string;
  mindmap_mermaid: string;
  flowchart_mermaid: string;
  html_visualization: string;
  concepts_count: number;
  methods_count: number;
  experiments_count: number;
  figures_count: number;
  tables_count: number;
  nodes_count: number;
  edges_count: number;
  processing_time_seconds: number;
  created_at: string;
}

type Tab = 'summary' | 'mindmap' | 'flowchart' | 'claims' | 'figures' | 'concepts' | 'methods' | 'experiments' | 'graph' | 'qa';

const API_BASE = API_BASE_URL;

function FigureImage({ graphId, figure, className }: { graphId: string; figure: any; className: string }) {
  const [failed, setFailed] = useState(false);

  if (!figure.image_path || failed) {
    return (
      <p className="text-sm text-gray-500 italic">
        {failed
          ? 'This picture is no longer on the server. Run the analysis again to restore it.'
          : 'No picture is saved for this figure.'}
      </p>
    );
  }

  const url = `${API_BASE}/analysis/figure/${encodeURIComponent(graphId)}/${encodeURIComponent(figure.id)}`;
  return (
    <a href={url} target="_blank" rel="noopener noreferrer" title={`Open ${figure.label}`}>
      <img
        src={url}
        alt={figure.caption || figure.label}
        loading="lazy"
        onError={() => setFailed(true)}
        className={`bg-white border border-gray-200 rounded object-contain ${className}`}
      />
    </a>
  );
}

export function PaperAnalysisView({
  paperId,
  communityId,
  sessionId,
  arxivId,
  onClose
}: PaperAnalysisViewProps) {
  const { user } = useAuth();
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [loading, setLoading] = useState(true);
  const [processing, setProcessing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<Tab>('summary');
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<any>(null);
  const [askingQuestion, setAskingQuestion] = useState(false);
  const [manualUrl, setManualUrl] = useState('');
  const [showUrlInput, setShowUrlInput] = useState(false);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [analysisProgress, setAnalysisProgress] = useState<number>(0);
  const [analysisMessage, setAnalysisMessage] = useState<string>('');
  const [paperTitle, setPaperTitle] = useState<string>('');

  // Fetch paper title for job tracking
  useEffect(() => {
    if (paperId) {
      supabase.from('papers').select('title').eq('id', paperId).maybeSingle()
        .then(({ data }) => {
          if (data?.title) setPaperTitle(data.title);
        });
    }
  }, [paperId]);

  useEffect(() => {
    // On mount: check localStorage for an active analysis job and resume polling
    const storageKey = `papercircle_analysis_job_${paperId}`;
    const stored = localStorage.getItem(storageKey);
    if (stored) {
      try {
        const job = JSON.parse(stored);
        if (job.jobId) {
          setActiveJobId(job.jobId);
          setProcessing(true);
          setLoading(false);
          // Check if still running via backend
          fetch(`${API_BASE}/analysis/status/${job.jobId}`)
            .then(res => res.ok ? res.json() : null)
            .then(status => {
              if (status && (status.status === 'running' || status.status === 'pending')) {
                setAnalysisProgress(status.progress || 0);
                setAnalysisMessage(status.message || 'Processing...');
                pollForJobCompletion(job.jobId);
              } else if (status && status.status === 'completed') {
                setProcessing(false);
                localStorage.removeItem(storageKey);
                loadAnalysis();
              } else {
                setProcessing(false);
                localStorage.removeItem(storageKey);
                loadAnalysis();
              }
            })
            .catch(() => {
              localStorage.removeItem(storageKey);
              setProcessing(false);
              loadAnalysis();
            });
          return; // Skip normal loadAnalysis
        }
      } catch {
        localStorage.removeItem(storageKey);
      }
    }
    loadAnalysis();
  }, [paperId, communityId, sessionId]);

  const loadAnalysis = async () => {
    setLoading(true);
    setError(null);

    try {
      const params = new URLSearchParams();
      if (communityId) params.append('community_id', communityId);
      if (sessionId) params.append('session_id', sessionId);

      const response = await fetch(
        `${API_BASE}/analysis/paper/${paperId}?${params.toString()}`
      );

      if (!response.ok) {
        throw new Error('Failed to load analysis');
      }

      const data = await response.json();
      if (data.status === 'not_found') {
        // No analysis exists yet
        setAnalysis(null);
        setError('No analysis found for this paper. Click "Analyze Paper" to generate one.');
      } else {
        setAnalysis(data);
      }
    } catch (err) {
      console.error('Error loading analysis:', err);
      setError(err instanceof Error ? err.message : 'Failed to load analysis');
    } finally {
      setLoading(false);
    }
  };

  const startAnalysis = async (providedUrl?: string) => {
    setProcessing(true);
    setError(null);

    const urlToUse = providedUrl || manualUrl;

    try {
      // Try normal analysis first
      let response = await fetch(`${API_BASE}/analysis/paper`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          paper_id: paperId,
          user_id: undefined,  // Will default to "system" on backend
          community_id: communityId,
          session_id: sessionId,
          manual_url: urlToUse || arxivId || undefined,
          force_reanalyze: false,
        }),
      });

      // If paper not found (404) or missing data (400) and we have arxivId, try with manual_url
      if ((response.status === 404 || response.status === 400) && arxivId) {
        console.log('Paper not in DB, trying analysis with arxiv URL:', arxivId);
        response = await fetch(`${API_BASE}/analysis/paper`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            paper_id: paperId,
            manual_url: arxivId.startsWith('http') ? arxivId : `https://arxiv.org/abs/${arxivId}`,
            community_id: communityId,
            session_id: sessionId,
            force_reanalyze: false,
          }),
        });

        if (response.ok) {
          const result = await response.json();
          if (result.status === 'processing') {
            const jobId = result.job_id;
            if (jobId) {
              setActiveJobId(jobId);
              localStorage.setItem(`papercircle_analysis_job_${paperId}`, JSON.stringify({
                jobId,
                paperId,
                paperTitle: paperTitle || 'Paper Analysis',
                jobType: 'analysis',
                startedAt: new Date().toISOString(),
              }));
              pollForJobCompletion(jobId);
            } else {
              pollForArxivCompletion(arxivId);
            }
            return;
          }
        }
      }

      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(errorData.detail || 'Failed to start analysis');
      }

      const result = await response.json();

      if (result.status === 'processing') {
        const jobId = result.job_id;
        if (jobId) {
          setActiveJobId(jobId);
          localStorage.setItem(`papercircle_analysis_job_${paperId}`, JSON.stringify({
            jobId,
            paperId,
            startedAt: new Date().toISOString(),
          }));
          pollForJobCompletion(jobId);
        } else {
          // Fallback: no job_id returned, use old polling
          pollForCompletion();
        }
      } else if (result.status === 'exists') {
        // Load existing analysis
        loadAnalysis();
      } else if (result.status === 'completed') {
        // Direct analysis complete
        setProcessing(false);
        loadAnalysis();
      }
    } catch (err) {
      console.error('Error starting analysis:', err);
      const msg = err instanceof Error ? err.message : 'Failed to start analysis';
      setError(msg);
      if (msg.toLowerCase().includes('no arxiv_id') || msg.toLowerCase().includes('no paper url') || msg.toLowerCase().includes('manual_url')) {
        setShowUrlInput(true);
      }
      setProcessing(false);
    }
  };

  const pollForJobCompletion = (jobId: string) => {
    const storageKey = `papercircle_analysis_job_${paperId}`;

    const poll = async () => {
      try {
        const response = await fetch(`${API_BASE}/analysis/status/${jobId}`);
        if (!response.ok) {
          throw new Error('Failed to get analysis status');
        }

        const statusData = await response.json();
        console.log('Analysis status:', statusData);

        if (statusData.progress !== undefined) setAnalysisProgress(statusData.progress);
        if (statusData.message) setAnalysisMessage(statusData.message);

        if (statusData.status === 'completed') {
          setProcessing(false);
          setActiveJobId(null);
          localStorage.removeItem(storageKey);
          loadAnalysis(); // Reload from DB
          return;
        } else if (statusData.status === 'failed') {
          setError(statusData.message || 'Analysis failed');
          setProcessing(false);
          setActiveJobId(null);
          localStorage.removeItem(storageKey);
          return;
        } else if (statusData.status === 'cancelled') {
          setError('Analysis was cancelled.');
          setProcessing(false);
          setActiveJobId(null);
          localStorage.removeItem(storageKey);
          return;
        }

        // Still processing
        setTimeout(poll, 5000);
      } catch (err) {
        console.error('Error polling analysis status:', err);
        setError(err instanceof Error ? err.message : 'Failed to get analysis status');
        setProcessing(false);
        setActiveJobId(null);
      }
    };

    poll();
  };

  const pollForCompletion = () => {
    const interval = setInterval(async () => {
      try {
        const params = new URLSearchParams();
        if (communityId) params.append('community_id', communityId);
        if (sessionId) params.append('session_id', sessionId);

        const response = await fetch(
          `${API_BASE}/analysis/paper/${paperId}?${params.toString()}`
        );

        if (response.ok) {
          const data = await response.json();
          if (data.status !== 'not_found') {
            setAnalysis(data);
            setProcessing(false);
            clearInterval(interval);
          }
        }
      } catch (err) {
        console.error('Error polling for analysis:', err);
      }
    }, 5000);

    // Stop polling after 5 minutes
    setTimeout(() => {
      clearInterval(interval);
      setProcessing(false);
    }, 300000);
  };

  const pollForArxivCompletion = (arxivIdToCheck: string) => {
    const interval = setInterval(async () => {
      try {
        const params = new URLSearchParams();
        if (communityId) params.append('community_id', communityId);
        if (sessionId) params.append('session_id', sessionId);

        const response = await fetch(
          `${API_BASE}/analysis/arxiv/${arxivIdToCheck}?${params.toString()}`
        );

        if (response.ok) {
          const data = await response.json();
          setAnalysis(data);
          setProcessing(false);
          clearInterval(interval);
        }
      } catch (err) {
        console.error('Error polling for arxiv analysis:', err);
      }
    }, 5000); // Poll every 5 seconds

    // Stop polling after 5 minutes
    setTimeout(() => {
      clearInterval(interval);
      setProcessing(false);
      setError('Analysis is taking longer than expected. Please check back later.');
    }, 300000);
  };

  const askQuestion = async () => {
    if (!question.trim() || !analysis) return;

    setAskingQuestion(true);
    try {
      const response = await fetch(`${API_BASE}/analysis/ask`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          analysis_id: analysis.id,
          question: question,
          user_id: user?.id,
        }),
      });

      if (!response.ok) {
        throw new Error('Failed to get answer');
      }

      const data = await response.json();
      setAnswer(data);
    } catch (err) {
      console.error('Error asking question:', err);
      setError(err instanceof Error ? err.message : 'Failed to get answer');
    } finally {
      setAskingQuestion(false);
    }
  };

  const downloadAnalysis = (format: 'json' | 'markdown' | 'mindmap' | 'flowchart') => {
    if (!analysis) return;

    let content = '';
    let filename = '';
    let mimeType = '';

    switch (format) {
      case 'json':
        content = JSON.stringify(analysis.analysis_data, null, 2);
        filename = `paper_${paperId}_analysis.json`;
        mimeType = 'application/json';
        break;
      case 'markdown':
        content = analysis.markdown_summary;
        filename = `paper_${paperId}_summary.md`;
        mimeType = 'text/markdown';
        break;
      case 'mindmap':
        content = analysis.mindmap_mermaid;
        filename = `paper_${paperId}_mindmap.mermaid`;
        mimeType = 'text/plain';
        break;
      case 'flowchart':
        content = analysis.flowchart_mermaid;
        filename = `paper_${paperId}_flowchart.mermaid`;
        mimeType = 'text/plain';
        break;
    }

    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  const renderClaims = () => {
    if (!analysis?.analysis_data?.nodes) return null;

    const nodes: any[] = Object.values(analysis.analysis_data.nodes);
    const edges: any[] = Object.values(analysis.analysis_data.edges || {});
    const titles = new Map(nodes.map((node) => [node.id, node.title]));
    const researchQuestion = nodes.find((node) => node.type === 'question');
    const claims = nodes
      .filter((node) => node.type === 'claim' || node.properties?.main_claim)
      .sort((a, b) =>
        (a.properties?.main_claim || Infinity) > (b.properties?.main_claim || Infinity) ? 1 : -1
      );

    const linked = (id: string, type: string) =>
      edges
        .filter((edge) => edge.type === type && edge.target_id === id && titles.has(edge.source_id))
        .map((edge) => titles.get(edge.source_id));

    // Figures named by the claim itself or by the evidence that supports it
    const figuresOf = (id: string) => {
      const sources = new Set([
        id,
        ...edges
          .filter((edge) => edge.type === 'supports' && edge.target_id === id)
          .map((edge) => edge.source_id)
      ]);
      const targets = new Set(
        edges
          .filter((edge) => edge.type === 'illustrated_by' && sources.has(edge.source_id))
          .map((edge) => edge.target_id)
      );
      return nodes.filter((node) => node.type === 'figure' && node.image_path && targets.has(node.id));
    };

    return (
      <div className="space-y-4">
        {researchQuestion && (
          <div className="bg-gray-50 rounded-lg p-4 border border-gray-200">
            <p className="text-sm text-gray-600">Research question</p>
            <h3 className="text-lg font-semibold text-gray-900">{researchQuestion.description}</h3>
          </div>
        )}
        <h3 className="text-lg font-semibold text-gray-900">Claims ({claims.length})</h3>
        {claims.length === 0 && (
          <p className="text-gray-600 text-sm">
            No claims in this analysis. Analyses made before claims were added need to be run again.
          </p>
        )}
        <div className="grid gap-4">
          {claims.map((claim) => (
            <div key={claim.id} className="bg-purple-50 rounded-lg p-4 border border-purple-200">
              <h4 className="font-semibold text-purple-900 mb-2">{claim.title}</h4>
              <p className="text-gray-700 text-sm mb-2">{claim.description}</p>
              {claim.properties?.quote && (
                <blockquote className="border-l-2 border-purple-300 pl-3 text-sm text-gray-600 mb-2">
                  {claim.properties.quote}
                </blockquote>
              )}
              {[
                ['Supported by', 'supports'],
                ['Caused by', 'causes'],
                ['Contradicted by', 'contradicts'],
                ['Limited by', 'limits']
              ].map(([label, type]) => {
                const names = linked(claim.id, type);
                return names.length > 0 && (
                  <p key={type} className="text-sm text-gray-700">
                    <span className="font-medium text-purple-800">{label}:</span> {names.join('; ')}
                  </p>
                );
              })}
              {figuresOf(claim.id).length > 0 && (
                <div className="flex flex-wrap gap-4 my-3">
                  {figuresOf(claim.id).map((figure) => (
                    <figure key={figure.id} className="max-w-[14rem]">
                      <FigureImage
                        graphId={analysis.analysis_data.paper_id}
                        figure={figure}
                        className="h-36 w-56"
                      />
                      <figcaption className="text-xs text-gray-600 mt-1">{figure.label}</figcaption>
                    </figure>
                  ))}
                </div>
              )}
              {claim.origin_pages?.length > 0 && (
                <span className="text-xs text-purple-600">
                  Pages: {claim.origin_pages.join(', ')}
                </span>
              )}
            </div>
          ))}
        </div>
      </div>
    );
  };

  const renderFigures = () => {
    if (!analysis?.analysis_data?.nodes) return null;

    const nodes: any[] = Object.values(analysis.analysis_data.nodes);
    const edges: any[] = Object.values(analysis.analysis_data.edges || {});
    const titles = new Map(nodes.map((node) => [node.id, node.title]));
    const figures = nodes.filter((node) => node.type === 'figure');

    return (
      <div className="space-y-4">
        <h3 className="text-lg font-semibold text-gray-900">Figures ({figures.length})</h3>
        {figures.length > 0 && figures.every((figure) => !figure.image_path) && (
          <p className="text-gray-600 text-sm">
            Analyses made before pictures were saved need to be run again to show them.
          </p>
        )}
        <div className="grid gap-4">
          {figures.map((figure) => {
            const statements = edges
              .filter((edge) =>
                edge.type === 'illustrated_by' && edge.target_id === figure.id && titles.has(edge.source_id)
              )
              .map((edge) => ({ id: edge.source_id, title: titles.get(edge.source_id) }));
            return (
              <div key={figure.id} className="bg-gray-50 rounded-lg p-4 border border-gray-200">
                <h4 className="font-semibold text-gray-900 mb-2">{figure.label}</h4>
                <FigureImage
                  graphId={analysis.analysis_data.paper_id}
                  figure={figure}
                  className="max-h-[28rem] max-w-full"
                />
                <p className="text-gray-700 text-sm mt-2">{figure.caption}</p>
                {figure.properties?.figure_note && (
                  <div className="mt-3 bg-amber-50 border border-amber-200 rounded p-3 text-sm text-gray-700">
                    <p className="font-medium text-amber-900">
                      Read from the picture by AI. Values are approximate and not checked.
                    </p>
                    <p className="mt-1">{figure.properties.figure_note.shows}</p>
                    {figure.properties.figure_note.axes?.length > 0 && (
                      <p className="mt-1">Axes: {figure.properties.figure_note.axes.join('; ')}</p>
                    )}
                    {figure.properties.figure_note.readings?.length > 0 && (
                      <ul className="list-disc pl-5 mt-1">
                        {figure.properties.figure_note.readings.map((reading: any, i: number) => (
                          <li key={i}>{reading.what}: {reading.value}</li>
                        ))}
                      </ul>
                    )}
                    {figure.properties.figure_note.unreadable && (
                      <p className="mt-1 text-gray-600">
                        Could not be read: {figure.properties.figure_note.unreadable}
                      </p>
                    )}
                  </div>
                )}
                {statements.length > 0 && (
                  <div className="mt-2 text-sm text-gray-700">
                    <p className="font-medium">Statements that refer to it</p>
                    <ul className="list-disc pl-5">
                      {statements.map((statement) => (
                        <li key={statement.id}>{statement.title}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {figure.origin_pages?.length > 0 && (
                  <span className="text-xs text-gray-600">Page: {figure.origin_pages.join(', ')}</span>
                )}
              </div>
            );
          })}
        </div>
      </div>
    );
  };

  const renderConcepts = () => {
    if (!analysis?.analysis_data?.nodes) return null;

    // Convert nodes dict to array if needed
    const nodesArray = Array.isArray(analysis.analysis_data.nodes)
      ? analysis.analysis_data.nodes
      : Object.values(analysis.analysis_data.nodes);

    const concepts = nodesArray.filter(
      (node: any) => node.type === 'concept'
    );

    return (
      <div className="space-y-4">
        <h3 className="text-lg font-semibold text-gray-900">
          Concepts ({concepts.length})
        </h3>
        <div className="grid gap-4">
          {concepts.map((concept: any) => (
            <div key={concept.id} className="bg-blue-50 rounded-lg p-4 border border-blue-200">
              <h4 className="font-semibold text-blue-900 mb-2">{concept.title}</h4>
              <p className="text-gray-700 text-sm mb-2">{concept.description}</p>
              {concept.origin_pages && concept.origin_pages.length > 0 && (
                <span className="text-xs text-blue-600">
                  Pages: {concept.origin_pages.join(', ')}
                </span>
              )}
            </div>
          ))}
        </div>
      </div>
    );
  };

  const renderMethods = () => {
    if (!analysis?.analysis_data?.nodes) return null;

    // Convert nodes dict to array if needed
    const nodesArray = Array.isArray(analysis.analysis_data.nodes)
      ? analysis.analysis_data.nodes
      : Object.values(analysis.analysis_data.nodes);

    const methods = nodesArray.filter(
      (node: any) => node.type === 'method'
    );

    return (
      <div className="space-y-4">
        <h3 className="text-lg font-semibold text-gray-900">
          Methods ({methods.length})
        </h3>
        <div className="grid gap-4">
          {methods.map((method: any) => (
            <div key={method.id} className="bg-orange-50 rounded-lg p-4 border border-orange-200">
              <h4 className="font-semibold text-orange-900 mb-2">{method.title}</h4>
              <p className="text-gray-700 text-sm mb-2">{method.description}</p>
              {method.origin_pages && method.origin_pages.length > 0 && (
                <span className="text-xs text-orange-600">
                  Pages: {method.origin_pages.join(', ')}
                </span>
              )}
            </div>
          ))}
        </div>
      </div>
    );
  };

  const renderExperiments = () => {
    if (!analysis?.analysis_data?.nodes) return null;

    // Convert nodes dict to array if needed
    const nodesArray = Array.isArray(analysis.analysis_data.nodes)
      ? analysis.analysis_data.nodes
      : Object.values(analysis.analysis_data.nodes);

    const experiments = nodesArray.filter(
      (node: any) => node.type === 'experiment'
    );

    return (
      <div className="space-y-4">
        <h3 className="text-lg font-semibold text-gray-900">
          Experiments ({experiments.length})
        </h3>
        <div className="grid gap-4">
          {experiments.map((experiment: any) => (
            <div key={experiment.id} className="bg-green-50 rounded-lg p-4 border border-green-200">
              <h4 className="font-semibold text-green-900 mb-2">{experiment.title}</h4>
              <p className="text-gray-700 text-sm mb-2">{experiment.description}</p>
              {experiment.properties?.key_results && (
                <div className="mt-2">
                  <p className="text-sm font-medium text-green-800">Key Results:</p>
                  <ul className="list-disc list-inside text-sm text-gray-700">
                    {experiment.properties.key_results.map((result: string, idx: number) => (
                      <li key={idx}>{result}</li>
                    ))}
                  </ul>
                </div>
              )}
              {experiment.origin_pages && experiment.origin_pages.length > 0 && (
                <span className="text-xs text-green-600">
                  Pages: {experiment.origin_pages.join(', ')}
                </span>
              )}
            </div>
          ))}
        </div>
      </div>
    );
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center h-64">
        <Loader className="w-8 h-8 animate-spin text-blue-500" />
      </div>
    );
  }

  if (!analysis && !processing) {
    return (
      <div className="bg-white rounded-lg shadow p-6">
        <div className="text-center">
          <Brain className="w-16 h-16 text-gray-400 mx-auto mb-4" />
          <h3 className="text-lg font-semibold text-gray-900 mb-2">
            No Analysis Available
          </h3>
          <p className="text-gray-600 mb-6">
            {error || 'This paper has not been analyzed yet. Generate a mind graph to unlock insights.'}
          </p>
          <button
            onClick={() => startAnalysis()}
            className="bg-blue-500 text-white px-6 py-2 rounded-lg hover:bg-blue-600 transition-colors"
          >
            <Brain className="w-5 h-5 inline mr-2" />
            Analyze Paper
          </button>

          {showUrlInput && (
            <div className="mt-8 max-w-md mx-auto p-4 bg-blue-50 rounded-xl border border-blue-100 animate-in fade-in slide-in-from-top-4 duration-500">
              <h4 className="text-sm font-semibold text-blue-900 mb-2 flex items-center gap-2">
                <ExternalLink className="w-4 h-4" />
                Provide Paper URL
              </h4>
              <p className="text-xs text-blue-700 mb-4">
                This paper is missing a PDF link. Please provide an arXiv URL (e.g., https://arxiv.org/abs/2401.00001) or a direct PDF link.
              </p>
              <div className="flex gap-2">
                <input
                  type="text"
                  placeholder="https://..."
                  value={manualUrl}
                  onChange={(e) => setManualUrl(e.target.value)}
                  className="flex-1 px-3 py-2 text-sm border border-blue-200 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent outline-none"
                />
                <button
                  onClick={() => startAnalysis()}
                  disabled={!manualUrl.trim()}
                  className="bg-blue-600 text-white px-4 py-2 rounded-lg hover:bg-blue-700 transition-colors text-sm font-medium disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  Start
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    );
  }

  const cancelAnalysis = async () => {
    if (!activeJobId) return;
    try {
      await fetch(`${API_BASE}/analysis/cancel/${activeJobId}`, { method: 'POST' });
    } catch (err) {
      console.error('Failed to cancel analysis:', err);
    }
    setProcessing(false);
    setActiveJobId(null);
    setError('Analysis cancelled.');
    localStorage.removeItem(`papercircle_analysis_job_${paperId}`);
  };

  if (processing) {
    return (
      <div className="bg-white rounded-lg shadow p-6">
        <div className="text-center">
          <Loader className="w-16 h-16 text-blue-500 mx-auto mb-4 animate-spin" />
          <h3 className="text-lg font-semibold text-gray-900 mb-2">
            Analyzing Paper...
          </h3>
          <p className="text-gray-600 mb-4">
            {analysisMessage || 'This may take a few minutes. The page will update automatically when complete.'}
          </p>

          {/* Progress bar */}
          {analysisProgress > 0 && (
            <div className="max-w-md mx-auto mb-4">
              <div className="flex items-center justify-between text-sm mb-1">
                <span className="text-gray-600">Progress</span>
                <span className="font-medium text-blue-600">{analysisProgress}%</span>
              </div>
              <div className="w-full h-2 bg-gray-200 rounded-full overflow-hidden">
                <div
                  className="h-full bg-blue-500 transition-all duration-500 ease-out rounded-full"
                  style={{ width: `${analysisProgress}%` }}
                />
              </div>
            </div>
          )}

          {/* Cancel button */}
          {activeJobId && (
            <button
              onClick={cancelAnalysis}
              className="mt-2 px-4 py-2 bg-red-100 text-red-700 rounded-lg hover:bg-red-200 transition-colors text-sm font-medium"
            >
              Cancel Analysis
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="bg-white rounded-lg shadow">
      {/* Header */}
      <div className="border-b border-gray-200 p-6">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-2xl font-bold text-gray-900 flex items-center">
            <Brain className="w-8 h-8 text-blue-500 mr-3" />
            Paper Mind Graph
          </h2>
          <div className="flex gap-2">
            <button
              onClick={() => downloadAnalysis('json')}
              className="px-3 py-2 text-sm bg-gray-100 hover:bg-gray-200 rounded-lg transition-colors flex items-center"
            >
              <Download className="w-4 h-4 mr-1" />
              JSON
            </button>
            <button
              onClick={() => downloadAnalysis('markdown')}
              className="px-3 py-2 text-sm bg-gray-100 hover:bg-gray-200 rounded-lg transition-colors flex items-center"
            >
              <Download className="w-4 h-4 mr-1" />
              Markdown
            </button>
            <button
              onClick={() => startAnalysis()}
              className="px-3 py-2 text-sm bg-blue-500 hover:bg-blue-600 text-white rounded-lg transition-colors flex items-center"
            >
              <RefreshCw className="w-4 h-4 mr-1" />
              Re-analyze
            </button>
          </div>
        </div>

        {/* Stats */}
        <div className="grid grid-cols-4 gap-4">
          <div className="bg-blue-50 rounded-lg p-3">
            <div className="flex items-center">
              <Lightbulb className="w-5 h-5 text-blue-500 mr-2" />
              <div>
                <p className="text-xs text-gray-600">Concepts</p>
                <p className="text-lg font-semibold text-gray-900">{analysis?.concepts_count || 0}</p>
              </div>
            </div>
          </div>
          <div className="bg-orange-50 rounded-lg p-3">
            <div className="flex items-center">
              <Wrench className="w-5 h-5 text-orange-500 mr-2" />
              <div>
                <p className="text-xs text-gray-600">Methods</p>
                <p className="text-lg font-semibold text-gray-900">{analysis?.methods_count || 0}</p>
              </div>
            </div>
          </div>
          <div className="bg-green-50 rounded-lg p-3">
            <div className="flex items-center">
              <FlaskConical className="w-5 h-5 text-green-500 mr-2" />
              <div>
                <p className="text-xs text-gray-600">Experiments</p>
                <p className="text-lg font-semibold text-gray-900">{analysis?.experiments_count || 0}</p>
              </div>
            </div>
          </div>
          <div className="bg-purple-50 rounded-lg p-3">
            <div className="flex items-center">
              <Network className="w-5 h-5 text-purple-500 mr-2" />
              <div>
                <p className="text-xs text-gray-600">Nodes</p>
                <p className="text-lg font-semibold text-gray-900">{analysis?.nodes_count || 0}</p>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Tabs */}
      <div className="border-b border-gray-200">
        <div className="flex overflow-x-auto">
          <button
            onClick={() => setActiveTab('summary')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'summary'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <FileText className="w-4 h-4 inline mr-2" />
            Summary
          </button>
          <button
            onClick={() => setActiveTab('mindmap')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'mindmap'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <Brain className="w-4 h-4 inline mr-2" />
            Mind Map
          </button>
          <button
            onClick={() => setActiveTab('flowchart')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'flowchart'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <Network className="w-4 h-4 inline mr-2" />
            Flowchart
          </button>
          <button
            onClick={() => setActiveTab('claims')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'claims'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <Quote className="w-4 h-4 inline mr-2" />
            Claims
          </button>
          <button
            onClick={() => setActiveTab('figures')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'figures'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <Image className="w-4 h-4 inline mr-2" />
            Figures
          </button>
          <button
            onClick={() => setActiveTab('concepts')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'concepts'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <Lightbulb className="w-4 h-4 inline mr-2" />
            Concepts
          </button>
          <button
            onClick={() => setActiveTab('methods')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'methods'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <Wrench className="w-4 h-4 inline mr-2" />
            Methods
          </button>
          <button
            onClick={() => setActiveTab('experiments')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'experiments'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <FlaskConical className="w-4 h-4 inline mr-2" />
            Experiments
          </button>
          <button
            onClick={() => setActiveTab('graph')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'graph'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <Network className="w-4 h-4 inline mr-2" />
            Interactive Graph
          </button>
          <button
            onClick={() => setActiveTab('qa')}
            className={`px-6 py-3 text-sm font-medium whitespace-nowrap ${activeTab === 'qa'
              ? 'border-b-2 border-blue-500 text-blue-600'
              : 'text-gray-600 hover:text-gray-900'
              }`}
          >
            <MessageSquare className="w-4 h-4 inline mr-2" />
            Q&A
          </button>
        </div>
      </div>

      {/* Content */}
      <div className="p-6">
        {activeTab === 'summary' && analysis && (
          <div className="prose max-w-none">
            <div className="whitespace-pre-wrap font-mono text-sm bg-gray-50 p-4 rounded-lg">
              {analysis.markdown_summary}
            </div>
          </div>
        )}

        {activeTab === 'mindmap' && analysis && (
          <div className="bg-gray-50 p-6 rounded-lg overflow-auto">
            <Mermaid chart={analysis.mindmap_mermaid} />
          </div>
        )}

        {activeTab === 'flowchart' && analysis && (
          <div className="bg-gray-50 p-6 rounded-lg overflow-auto">
            <Mermaid chart={analysis.flowchart_mermaid} />
          </div>
        )}

        {activeTab === 'claims' && analysis && renderClaims()}
        {activeTab === 'figures' && analysis && renderFigures()}
        {activeTab === 'concepts' && analysis && renderConcepts()}
        {activeTab === 'methods' && analysis && renderMethods()}
        {activeTab === 'experiments' && analysis && renderExperiments()}

        {activeTab === 'graph' && (
          <div className="bg-gray-50 p-6 rounded-lg">
            <InteractiveGraph
              nodes={analysis.analysis_data?.nodes || {}}
              edges={analysis.analysis_data?.edges || {}}
            />
          </div>
        )}

        {activeTab === 'qa' && (
          <div className="space-y-6">
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-2">
                Ask a question about this paper:
              </label>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={question}
                  onChange={(e) => setQuestion(e.target.value)}
                  onKeyPress={(e) => e.key === 'Enter' && askQuestion()}
                  placeholder="What are the main contributions?"
                  className="flex-1 px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-transparent"
                />
                <button
                  onClick={askQuestion}
                  disabled={askingQuestion || !question.trim()}
                  className="px-6 py-2 bg-blue-500 text-white rounded-lg hover:bg-blue-600 disabled:bg-gray-300 disabled:cursor-not-allowed transition-colors"
                >
                  {askingQuestion ? (
                    <Loader className="w-5 h-5 animate-spin" />
                  ) : (
                    'Ask'
                  )}
                </button>
              </div>
            </div>

            {answer && (
              <div className="bg-blue-50 border border-blue-200 rounded-lg p-4">
                <h4 className="font-semibold text-blue-900 mb-2">Answer:</h4>
                <p className="text-gray-800 mb-4">{answer.answer}</p>

                {answer.relevant_sections && answer.relevant_sections.length > 0 && (
                  <div className="mb-2">
                    <p className="text-sm font-medium text-blue-800">Sections:</p>
                    <p className="text-sm text-gray-700">{answer.relevant_sections.join(', ')}</p>
                  </div>
                )}

                {answer.relevant_figures && answer.relevant_figures.length > 0 && (
                  <div className="mb-2">
                    <p className="text-sm font-medium text-blue-800">Figures:</p>
                    <p className="text-sm text-gray-700">{answer.relevant_figures.join(', ')}</p>
                  </div>
                )}

                {answer.relevant_tables && answer.relevant_tables.length > 0 && (
                  <div>
                    <p className="text-sm font-medium text-blue-800">Tables:</p>
                    <p className="text-sm text-gray-700">{answer.relevant_tables.join(', ')}</p>
                  </div>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
