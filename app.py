from flask import Flask, render_template, request, redirect, url_for, flash, session, jsonify
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash
from itsdangerous import URLSafeTimedSerializer, SignatureExpired
import os
from datetime import datetime
from config import Config

app = Flask(__name__)
app.config.from_object(Config)

db = SQLAlchemy(app)

# Prevent caching of dynamic pages to avoid forward/back showing protected pages
@app.after_request
def add_no_cache_headers(response):
    # Skip static assets to allow normal caching
    if request.path.startswith('/static/'):
        return response
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

# Models
class User(db.Model):
    __tablename__ = 'users'  # Explicitly set table name to 'users' instead of default 'user'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    tasks = db.relationship('Task', backref='owner', lazy=True)
    sent_messages = db.relationship('ChatMessage', foreign_keys='ChatMessage.sender_id', backref='sender', lazy=True)
    received_messages = db.relationship('ChatMessage', foreign_keys='ChatMessage.receiver_id', backref='receiver', lazy=True)

class Task(db.Model):
    __tablename__ = 'tasks'
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(20), nullable=False, default='to_do')  # to_do, in_progress, done
    # Comment out priority column temporarily to avoid errors
    # priority = db.Column(db.String(20), nullable=False, default='medium')  # low, medium, high
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    team_visible = db.Column(db.Boolean, default=True)  # Make tasks visible to team by default
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    
    # Add property to handle missing priority column
    @property
    def priority(self):
        return 'medium'

    @priority.setter
    def priority(self, value):
        # No-op setter to avoid errors when forms submit priority
        pass

class UserActivity(db.Model):
    __tablename__ = 'user_activities'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    activity_type = db.Column(db.String(50), nullable=False)  # added, deleted, modified
    task_id = db.Column(db.Integer, nullable=True)
    task_title = db.Column(db.String(100), nullable=True)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship('User', backref='activities')

class ChatMessage(db.Model):
    __tablename__ = 'chat_messages'
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    receiver_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)  # Null for team-wide messages
    message = db.Column(db.Text, nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

# Analytics Models
class TaskAnalytics(db.Model):
    __tablename__ = 'task_analytics'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    task_id = db.Column(db.Integer, db.ForeignKey('tasks.id'), nullable=False)
    completion_time = db.Column(db.Integer, nullable=True)  # Time in hours from creation to completion
    status_changes = db.Column(db.Integer, default=0)  # Number of status changes
    bottleneck_detected = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    
    user = db.relationship('User', backref='task_analytics')
    task = db.relationship('Task', backref='analytics')

class TeamPerformance(db.Model):
    __tablename__ = 'team_performance'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    date = db.Column(db.Date, nullable=False)
    tasks_completed = db.Column(db.Integer, default=0)
    tasks_created = db.Column(db.Integer, default=0)
    active_hours = db.Column(db.Integer, default=0)  # Hours with activity
    messages_sent = db.Column(db.Integer, default=0)
    performance_score = db.Column(db.Float, default=0.0)  # Calculated score 0-100
    
    user = db.relationship('User', backref='performance_metrics')

class ProjectInsights(db.Model):
    __tablename__ = 'project_insights'
    id = db.Column(db.Integer, primary_key=True)
    insight_type = db.Column(db.String(50), nullable=False)  # completion_rate, bottleneck, trend, etc.
    insight_data = db.Column(db.JSON, nullable=False)  # JSON data for the insight
    severity = db.Column(db.String(20), default='info')  # low, medium, high, critical
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=True)

# Routes
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username')
        email = request.form.get('email')
        password = request.form.get('password')
        
        # Check if user already exists
        user_exists = User.query.filter_by(username=username).first() or User.query.filter_by(email=email).first()
        if user_exists:
            flash('Username or email already exists')
            return redirect(url_for('register'))
        
        # Create new user
        hashed_password = generate_password_hash(password, method='pbkdf2:sha256')
        new_user = User(username=username, email=email, password=hashed_password)
        db.session.add(new_user)
        db.session.commit()
        
        flash('Registration successful! Please login.')
        return redirect(url_for('login'))
    
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        
        # Check for admin login
        if username == 'admin' and password == 'team3':
            # Create admin user if it doesn't exist
            admin = User.query.filter_by(username='admin').first()
            if not admin:
                hashed_password = generate_password_hash('team3', method='pbkdf2:sha256')
                admin = User(username='admin', email='admin@nexusboard.com', password=hashed_password, is_admin=True)
                db.session.add(admin)
                db.session.commit()
            
            session['user_id'] = admin.id
            session['username'] = admin.username
            session['email'] = admin.email
            session['is_admin'] = True
            flash('Admin login successful!')
            return redirect(url_for('admin_dashboard'))
        
        # Regular user login
        user = User.query.filter_by(username=username).first()
        
        if user and check_password_hash(user.password, password):
            session['user_id'] = user.id
            session['username'] = user.username
            session['email'] = user.email
            session['is_admin'] = user.is_admin
            flash('Login successful!')
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid username or password')
            # Redirect to avoid POST resubmission when navigating back
            return redirect(url_for('login'))
    
    return render_template('login.html')

@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out')
    return redirect(url_for('index'))

# Admin dashboard route
@app.route('/admin_dashboard')
def admin_dashboard():
    if 'user_id' not in session or not session.get('is_admin', False):
        flash('Admin access required')
        return redirect(url_for('login'))
    
    users = User.query.filter(User.is_admin == False).all()
    activities = UserActivity.query.order_by(UserActivity.timestamp.desc()).all()
    
    return render_template('admin_dashboard.html', users=users, activities=activities)

# Team chat routes
@app.route('/team_chat')
def team_chat():
    if 'user_id' not in session:
        flash('Please login first')
        return redirect(url_for('login'))
    
    users = User.query.all()
    messages = ChatMessage.query.order_by(ChatMessage.timestamp).all()
    
    return render_template('team_chat.html', users=users, messages=messages)

@app.route('/send_message', methods=['POST'])
def send_message():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    
    data = request.json
    message_text = data.get('message')
    receiver_id = data.get('receiver_id')
    
    if not message_text:
        return jsonify({'error': 'Message cannot be empty'}), 400
    
    new_message = ChatMessage(
        sender_id=session['user_id'],
        receiver_id=receiver_id if receiver_id else None,
        message=message_text
    )
    
    db.session.add(new_message)
    db.session.commit()
    
    return jsonify({
        'id': new_message.id,
        'sender': session['username'],
        'sender_id': session['user_id'],
        'message': message_text,
        'timestamp': new_message.timestamp.strftime('%Y-%m-%d %H:%M:%S')
    })

@app.route('/edit_message/<int:message_id>', methods=['PUT'])
def edit_message(message_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    
    data = request.json
    new_message_text = data.get('message')
    
    if not new_message_text:
        return jsonify({'error': 'Message cannot be empty'}), 400
    
    message = ChatMessage.query.get_or_404(message_id)
    
    # Check if the message belongs to the logged-in user
    if message.sender_id != session['user_id']:
        return jsonify({'error': 'You are not authorized to edit this message'}), 403
    
    message.message = new_message_text
    db.session.commit()
    
    return jsonify({
        'id': message.id,
        'message': new_message_text,
        'timestamp': message.timestamp.strftime('%Y-%m-%d %H:%M:%S')
    })

@app.route('/delete_message/<int:message_id>', methods=['DELETE'])
def delete_message(message_id):
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    
    message = ChatMessage.query.get_or_404(message_id)
    
    # Check if the message belongs to the logged-in user
    if message.sender_id != session['user_id']:
        return jsonify({'error': 'You are not authorized to delete this message'}), 403
    
    db.session.delete(message)
    db.session.commit()
    
    return jsonify({'success': True})

@app.route('/change_password', methods=['POST'])
def change_password():
    if 'user_id' not in session:
        flash('Please login first')
        return redirect(url_for('login'))
    
    current_password = request.form.get('current_password')
    new_password = request.form.get('new_password')
    confirm_password = request.form.get('confirm_password')
    
    # Get current user
    user = User.query.get(session['user_id'])
    
    # Verify current password
    if not check_password_hash(user.password, current_password):
        flash('Current password is incorrect')
        return redirect(url_for('dashboard'))
    
    # Check if new passwords match
    if new_password != confirm_password:
        flash('New passwords do not match')
        return redirect(url_for('dashboard'))
    
    # Update password
    user.password = generate_password_hash(new_password, method='pbkdf2:sha256')
    db.session.commit()
    
    flash('Password updated successfully')
    return redirect(url_for('dashboard'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        flash('Please login first')
        return redirect(url_for('login'))
    
    user_id = session['user_id']
    to_do_tasks = Task.query.filter_by(user_id=user_id, status='to_do').all()
    in_progress_tasks = Task.query.filter_by(user_id=user_id, status='in_progress').all()
    done_tasks = Task.query.filter_by(user_id=user_id, status='done').all()
    
    # Get team tasks (tasks from other users that are marked as team_visible)
    team_tasks = Task.query.filter(Task.user_id != user_id, Task.team_visible == True).order_by(Task.updated_at.desc()).all()
    
    # Get all users for the team progress section
    team_members = User.query.all()
    
    return render_template('dashboard.html', 
                          to_do_tasks=to_do_tasks, 
                          in_progress_tasks=in_progress_tasks, 
                          done_tasks=done_tasks,
                          team_tasks=team_tasks,
                          team_members=team_members)

# Standalone Task Management page
@app.route('/task_management')
def task_management():
    if 'user_id' not in session:
        flash('Please login first')
        return redirect(url_for('login'))

    user_id = session['user_id']
    to_do_tasks = Task.query.filter_by(user_id=user_id, status='to_do').all()
    in_progress_tasks = Task.query.filter_by(user_id=user_id, status='in_progress').all()
    done_tasks = Task.query.filter_by(user_id=user_id, status='done').all()

    return render_template('task_management.html',
                           to_do_tasks=to_do_tasks,
                           in_progress_tasks=in_progress_tasks,
                           done_tasks=done_tasks)

@app.route('/add_task', methods=['POST'])
def add_task():
    if 'user_id' not in session:
        flash('Please login first')
        return redirect(url_for('login'))
    
    title = request.form.get('title')
    description = request.form.get('description')
    status = request.form.get('status')
    
    new_task = Task(title=title, description=description, status=status, user_id=session['user_id'])
    db.session.add(new_task)
    db.session.commit()
    
    # Log activity
    activity = UserActivity(
        user_id=session['user_id'],
        activity_type='added',
        task_id=new_task.id,
        task_title=title
    )
    db.session.add(activity)
    db.session.commit()
    
    flash('Task added successfully!')
    return redirect(url_for('dashboard'))

@app.route('/edit_task/<int:task_id>', methods=['GET', 'POST'])
def edit_task(task_id):
    if 'user_id' not in session:
        flash('Please login first')
        return redirect(url_for('login'))
    
    task = Task.query.get_or_404(task_id)
    
    # Check if the task belongs to the logged-in user
    if task.user_id != session['user_id']:
        flash('You are not authorized to edit this task')
        return redirect(url_for('dashboard'))
    
    if request.method == 'POST':
        task.title = request.form.get('title')
        task.description = request.form.get('description')
        task.status = request.form.get('status')
        task.priority = request.form.get('priority', 'medium')
        
        db.session.commit()
        
        # Log activity
        activity = UserActivity(
            user_id=session['user_id'],
            activity_type='modified',
            task_id=task.id,
            task_title=task.title
        )
        db.session.add(activity)
        db.session.commit()
        
        flash('Task updated successfully!')
        return redirect(url_for('dashboard'))
    
    return render_template('edit_task.html', task=task)

@app.route('/delete_task/<int:task_id>')
def delete_task(task_id):
    if 'user_id' not in session:
        flash('Please login first')
        return redirect(url_for('login'))
    
    task = Task.query.get_or_404(task_id)
    
    # Check if the task belongs to the logged-in user
    if task.user_id != session['user_id']:
        flash('You are not authorized to delete this task')
        return redirect(url_for('dashboard'))
    
    task_title = task.title
    db.session.delete(task)
    db.session.commit()
    
    # Log activity
    activity = UserActivity(
        user_id=session['user_id'],
        activity_type='deleted',
        task_title=task_title
    )
    db.session.add(activity)
    db.session.commit()
    
    flash('Task deleted successfully!')
    return redirect(url_for('dashboard'))

# Analytics Routes
@app.route('/nexus_insights')
def nexus_insights():
    if 'user_id' not in session:
        flash('Please login first')
        return redirect(url_for('login'))
    
    return render_template('nexus_insights.html')

@app.route('/api/analytics/task_completion_rates')
def task_completion_rates():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    
    # Get task completion rates by user
    users = User.query.all()
    completion_data = []
    
    for user in users:
        total_tasks = Task.query.filter_by(user_id=user.id).count()
        completed_tasks = Task.query.filter_by(user_id=user.id, status='done').count()
        completion_rate = (completed_tasks / total_tasks * 100) if total_tasks > 0 else 0
        
        completion_data.append({
            'username': user.username,
            'total_tasks': total_tasks,
            'completed_tasks': completed_tasks,
            'completion_rate': round(completion_rate, 2)
        })
    
    return jsonify(completion_data)

@app.route('/api/analytics/team_performance')
def team_performance():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    
    # Get team performance data for the last 7 days
    from datetime import datetime, timedelta
    
    end_date = datetime.utcnow().date()
    start_date = end_date - timedelta(days=6)
    
    performance_data = []
    
    for i in range(7):
        current_date = start_date + timedelta(days=i)
        
        # Get performance metrics for each user on this date
        daily_data = {'date': current_date.strftime('%Y-%m-%d'), 'users': []}
        
        for user in User.query.all():
            # Count tasks completed on this date
            tasks_completed = Task.query.filter(
                Task.user_id == user.id,
                Task.status == 'done',
                db.func.date(Task.updated_at) == current_date
            ).count()
            
            # Count messages sent on this date
            messages_sent = ChatMessage.query.filter(
                ChatMessage.sender_id == user.id,
                db.func.date(ChatMessage.timestamp) == current_date
            ).count()
            
            daily_data['users'].append({
                'username': user.username,
                'tasks_completed': tasks_completed,
                'messages_sent': messages_sent
            })
        
        performance_data.append(daily_data)
    
    return jsonify(performance_data)

@app.route('/api/analytics/bottlenecks')
def detect_bottlenecks():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    
    # Detect potential bottlenecks
    bottlenecks = []
    
    # Find tasks that have been in progress for more than 3 days
    from datetime import datetime, timedelta
    
    cutoff_date = datetime.utcnow() - timedelta(days=3)
    
    stale_tasks = Task.query.filter(
        Task.status == 'in_progress',
        Task.updated_at < cutoff_date
    ).all()
    
    for task in stale_tasks:
        user = User.query.get(task.user_id)
        days_in_progress = (datetime.utcnow() - task.updated_at).days
        
        bottlenecks.append({
            'type': 'stale_task',
            'task_title': task.title,
            'username': user.username,
            'days_in_progress': days_in_progress,
            'severity': 'high' if days_in_progress > 7 else 'medium'
        })
    
    # Find users with high task accumulation
    for user in User.query.all():
        in_progress_count = Task.query.filter_by(user_id=user.id, status='in_progress').count()
        todo_count = Task.query.filter_by(user_id=user.id, status='to_do').count()
        
        if in_progress_count > 5:
            bottlenecks.append({
                'type': 'task_accumulation',
                'username': user.username,
                'in_progress_count': in_progress_count,
                'todo_count': todo_count,
                'severity': 'high' if in_progress_count > 10 else 'medium'
            })
    
    return jsonify(bottlenecks)

@app.route('/api/analytics/predictive_insights')
def predictive_insights():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401
    
    insights = []
    
    # Predict completion rates based on historical data
    for user in User.query.all():
        total_tasks = Task.query.filter_by(user_id=user.id).count()
        completed_tasks = Task.query.filter_by(user_id=user.id, status='done').count()
        
        if total_tasks > 0:
            current_rate = completed_tasks / total_tasks
            
            # Simple prediction: if completion rate is low, predict challenges
            if current_rate < 0.5 and total_tasks > 5:
                insights.append({
                    'type': 'completion_prediction',
                    'username': user.username,
                    'current_rate': round(current_rate * 100, 2),
                    'prediction': 'Low completion rate detected. Consider task prioritization.',
                    'confidence': 'medium'
                })
    
    # Predict team workload based on recent activity
    recent_tasks = Task.query.filter(
        Task.created_at >= datetime.utcnow() - timedelta(days=7)
    ).count()
    
    if recent_tasks > 20:
        insights.append({
            'type': 'workload_prediction',
            'recent_tasks': recent_tasks,
            'prediction': 'High task creation rate. Team may be overwhelmed.',
            'recommendation': 'Consider task distribution or deadline adjustments.'
        })
    
    return jsonify(insights)

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)